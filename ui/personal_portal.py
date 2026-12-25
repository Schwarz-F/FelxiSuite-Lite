"""Mitarbeiterportal von Sortware: Layout, UI-Ereignisse und Aktualisierung.

Die Ansichten sind aus ``personal.PersonalTab`` ohne funktionale
Aenderungen als Mixin ausgelagert. Alle Methoden bleiben in PersonalTab
unter ihren bisherigen Namen verfuegbar; Qt-Signale verwenden weiter
``self`` und der Initialisierungsweg bleibt unveraendert.
"""
from datetime import date, datetime, timedelta

from PySide6.QtCore import Qt, Signal, QSignalBlocker
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QScrollArea, QSizePolicy,
    QSplitter, QStackedWidget, QTabBar, QTextEdit, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from application.personal_buchungen_service import PersonalBuchungsService
from core.payroll import daten as _daten
from core.payroll import dokumente as _dok
from core.payroll import feiertage as _ft
from core.payroll import lauf as _lauf
from core.payroll import parameter as _param
from core.payroll import urlaub as _urlaub
from core.payroll import zeitregeln as _zeit
from core.record_operations import DatensatzKonflikt
from ui.formular_zeitfelder import DatumIsoFeld
from ui.sizing import wrap_in_scroll
from ui.zeit_eingabe import ZeitEingabe

GRUEN = "#4caf7d"
GELB = "#d9a441"
ROT = "#e06c6c"
_W_BEANTRAGT = "beantragt"
_W_GENEHMIGT = "genehmigt"
_W_ABGELEHNT = "abgelehnt"
_W_STORNIERT = "storniert"
_W_TAGE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag",
           "Samstag", "Sonntag"]


def load_mitarbeiter():
    """Die Personalverwaltung verwendet weiterhin denselben Datenleser."""
    return _daten.load_mitarbeiter()


class _Segment(QWidget):
    """Segment-Control (Mockup: 'Urlaub | Krank | Sonstiges'):
    Buttons-Reihe, genau einer aktiv; currentText()-API wie QComboBox
    (damit die bestehenden Slots unverändert funktionieren)."""

    changed = Signal()

    def __init__(self, werte):
        super().__init__()
        self._werte = list(werte)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._buttons = []
        self._index = 0
        for i, w in enumerate(self._werte):
            b = QPushButton(w)
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton { background:palette(base); border:1px solid "
                "palette(mid); padding:7px 14px; color:palette(placeholder-text); }"
                "QPushButton:checked { background:palette(highlight); color:palette(highlighted-text); "
                "border-color:palette(link); }"
                "QPushButton:hover { border-color:#555; }")
            b.clicked.connect(lambda _, ix=i: self._waehle(ix))
            lay.addWidget(b)
            self._buttons.append(b)

    def _waehle(self, ix):
        self._index = ix
        for i, b in enumerate(self._buttons):
            b.setChecked(i == ix)
        self.changed.emit()

    def currentText(self):
        return self._werte[self._index]

    def setCurrentText(self, w):
        if w in self._werte:
            self._waehle(self._werte.index(w))

    def currentIndex(self):
        return self._index


class MitarbeiterPortalMixin:
    """Portalmethoden; von ``PersonalTab`` eingebunden."""

    @staticmethod
    def _portal_card(titel):
        """Dunkle Karte im Portal-Stil (Mockup sas.html).
        ID-Selektoren! Ein generischer 'QFrame {...}'-Selektor würde
        auf ALLE QLabel-Kinder fallen (QLabel erbt QFrame) und jedem
        Label denselben Rahmen geben — genau das war der Kasten-Look."""
        karte = QFrame()
        karte.setObjectName("portalCard")
        karte.setStyleSheet(
            "QFrame#portalCard {"
            "border:1px solid palette(mid); border-radius:8px; }")
        v = QVBoxLayout(karte)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(10)
        h = QLabel(titel)
        h.setStyleSheet("color:palette(link); font-size:14px; font-weight:600;")
        v.addWidget(h)
        return karte, v

    @staticmethod
    def _portal_button_stylen(knopf, primar=False):
        """Konsistente Portal-Schnellaktionen, unabhängig vom Qt-Systemstil."""
        farbe = "palette(highlight)" if primar else "palette(alternate-base)"
        rand = "palette(link)" if primar else "palette(mid)"
        hover = "palette(link)" if primar else "palette(button)"
        textfarbe = "palette(highlighted-text)" if primar else "palette(text)"
        knopf.setCursor(Qt.PointingHandCursor)
        knopf.setStyleSheet(
            f"QPushButton {{background:{farbe}; border:1px solid {rand};"
            f"border-radius:6px; color:{textfarbe}; padding:6px 12px;"
            "font-size:12px; font-weight:600; min-height:16px;}"
            f"QPushButton:hover {{background:{hover};}}"
            "QPushButton:disabled {background:palette(alternate-base); border-color:palette(mid);"
            "color:palette(placeholder-text);}")

    @staticmethod
    def _portal_saldo_box(wert_lbl, beschriftung):
        box = QFrame()
        box.setObjectName("portalSaldo")
        box.setStyleSheet(
            "QFrame#portalSaldo { background:palette(base);"
            "border:1px solid palette(mid); border-radius:6px; }"
            "QFrame#portalSaldo QLabel { border:none; background:transparent; }")
        bv = QVBoxLayout(box)
        bv.setContentsMargins(10, 8, 10, 8)
        wert_lbl.setObjectName("portalSaldoWert")
        wert_lbl.setStyleSheet(
            "font-size:24px; font-weight:600; background:transparent;"
            "border:none;")
        lbl = QLabel(beschriftung)
        lbl.setStyleSheet("font-size:11px; color:palette(placeholder-text);"
                          "background:transparent; border:none;")
        bv.addWidget(wert_lbl)
        bv.addWidget(lbl)
        return box

    def _build_portal(self):
        """Mitarbeiter-Portal im Mockup-Stil (dunkle Cards):
        Zeit heute (Status-Dot + Uhr + Kommen/Pause/Weiter/Gehen),
        Urlaub & Abwesenheit (Saldo-Boxen, Segment Art, Werktage live),
        Dienstplan (7-Tage-Raster, ‹/› KW, pro Tag '+ Wunsch',
        Wünsche-Tabelle mit Zurückziehen), Lohnabrechnungen."""
        w = QWidget()
        w.setStyleSheet("QWidget { font-size:13px; }")
        v = QVBoxLayout(w)
        v.setContentsMargins(16, 14, 16, 18)
        v.setSpacing(14)

        # Klarer Kopf mit dem angemeldeten Mitarbeiter und seinem Unternehmen.
        hero = QFrame(w)
        hero.setObjectName("portalDashboardHero")
        hero.setStyleSheet(
            "QFrame#portalDashboardHero {border:1px solid palette(mid); border-radius:10px;}"
            "QFrame#portalDashboardHero QLabel {background:transparent; border:none;}")
        hero_box = QHBoxLayout(hero)
        hero_box.setContentsMargins(22, 17, 22, 17)
        hero_text = QVBoxLayout()
        hero_text.setSpacing(5)
        self.portal_dash_willkommen = QLabel("Dein Arbeitstag auf einen Blick")
        self.portal_dash_willkommen.setStyleSheet(
            "font-size:20px; font-weight:650; color:palette(text);")
        self.portal_dash_untertitel = QLabel("Dienstplan, Dokumente und Anträge an einem Ort")
        self.portal_dash_untertitel.setStyleSheet("color:palette(placeholder-text); font-size:12px;")
        hero_text.addWidget(self.portal_dash_willkommen)
        hero_text.addWidget(self.portal_dash_untertitel)
        hero_box.addLayout(hero_text, 1)
        self.portal_dash_firma = QLabel("MITARBEITERPORTAL")
        self.portal_dash_firma.setAlignment(Qt.AlignCenter)
        self.portal_dash_firma.setStyleSheet(
            "background:palette(highlight); color:palette(text); border:1px solid palette(mid);"
            "border-radius:6px; padding:8px 12px; font-size:11px; font-weight:600;")
        hero_box.addWidget(self.portal_dash_firma)
        v.addWidget(hero)

        # ---------------- Karte 1: Meine Zeit heute ----------------
        gb, vg = self._portal_card("Meine Zeit heute")
        zeit_row = QHBoxLayout()
        zeit_row.setSpacing(20)
        info = QVBoxLayout()
        state_row = QHBoxLayout()
        state_row.setSpacing(8)
        self.lbl_portal_dot = QLabel("●")
        self.lbl_portal_dot.setFixedWidth(14)
        self.lbl_portal_dot.setStyleSheet("color:palette(placeholder-text); font-size:13px;")
        self.lbl_portal_status = QLabel("Nicht eingestempelt")
        self.lbl_portal_status.setStyleSheet(
            "font-size:13px; font-weight:600; color:palette(text);")
        state_row.addWidget(self.lbl_portal_dot)
        state_row.addWidget(self.lbl_portal_status)
        state_row.addStretch(1)
        info.addLayout(state_row)
        self.lbl_portal_hinweis = QLabel(
            "Dein Benutzer ist noch keinem Mitarbeiter zugeordnet. "
            "Stempeln ist erst möglich, wenn das unter Personal → "
            "Mitarbeiter (Software-Konto) eingerichtet ist.")
        self.lbl_portal_hinweis.setStyleSheet("color:#d9a441; font-size:12px;")
        self.lbl_portal_hinweis.setWordWrap(True)
        info.addWidget(self.lbl_portal_hinweis)
        self.lbl_portal_uhr = QLabel("--:--:--")
        self.lbl_portal_uhr.setStyleSheet(
            "font-size:26px; font-weight:300; color:palette(text);"
            "font-family:'IBM Plex Mono',Consolas,monospace;")
        zeit_row.addLayout(info, 1)
        zeit_row.addWidget(self.lbl_portal_uhr)
        self.b_portal_kommen = QPushButton("Kommen")
        self.b_portal_kommen.setMinimumSize(96, 38)
        self.b_portal_kommen.clicked.connect(
            lambda: self._stempel_mit_pause("kommen"))
        self.b_portal_pause = QPushButton("Pause")
        self.b_portal_pause.setMinimumSize(96, 38)
        self.b_portal_pause.setProperty("class", "secondary")
        self.b_portal_pause.setToolTip(
            "Pause starten/beenden (wird der Arbeitszeit zugeordnet)")
        self.b_portal_pause.clicked.connect(self._portal_pause_toggle)
        self.b_portal_gehen = QPushButton("Gehen")
        self.b_portal_gehen.setMinimumSize(96, 38)
        self.b_portal_gehen.setProperty("class", "danger")
        self.b_portal_gehen.clicked.connect(
            lambda: self._stempel_mit_pause("gehen"))
        for b in (self.b_portal_kommen, self.b_portal_pause,
                  self.b_portal_gehen):
            zeit_row.addWidget(b)
        vg.addLayout(zeit_row)
        self.lbl_portal_dokumente_hint = QLabel(
            "Die Zeitbuchungen für heute werden automatisch in deinem Stundenzettel berücksichtigt.")
        self.lbl_portal_dokumente_hint.setStyleSheet("color:palette(placeholder-text); font-size:12px;")
        vg.addWidget(self.lbl_portal_dokumente_hint)
        gb.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)

        # Zwei konkrete Dokumentenschnellzugriffe ohne die Lohnliste auf die
        # Übersicht zu duplizieren. PDFs bleiben hinter den Rechteprüfungen.
        dokumente, dbox = self._portal_card("Meine Dokumente")
        dokumente.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.portal_dash_stunden_info = QLabel("Monatlicher Arbeitszeitnachweis")
        self.portal_dash_stunden_info.setStyleSheet("color:palette(placeholder-text); font-size:12px;")
        dbox.addWidget(self.portal_dash_stunden_info)
        self.portal_dash_stunden_btn = QPushButton("Stundenzettel öffnen   ↗")
        self._portal_button_stylen(self.portal_dash_stunden_btn, primar=True)
        self.portal_dash_stunden_btn.clicked.connect(self._portal_aktueller_stundenzettel_oeffnen)
        self.portal_dash_stunden_btn.setEnabled(False)
        self.portal_dash_stunden_btn.setToolTip("Stundenzettel des aktuellen Monats als PDF speichern")
        dbox.addWidget(self.portal_dash_stunden_btn)
        self.portal_dash_lohn_info = QLabel("Noch keine freigegebene Abrechnung")
        self.portal_dash_lohn_info.setStyleSheet("color:palette(placeholder-text); font-size:12px;")
        dbox.addWidget(self.portal_dash_lohn_info)
        self.portal_dash_lohn_btn = QPushButton("Aktuelle Lohnabrechnung   ↗")
        self.portal_dash_lohn_btn.setProperty("class", "secondary")
        self._portal_button_stylen(self.portal_dash_lohn_btn)
        self.portal_dash_lohn_btn.clicked.connect(self._portal_aktuelle_abrechnung_oeffnen)
        self.portal_dash_lohn_btn.setEnabled(False)
        dbox.addWidget(self.portal_dash_lohn_btn)
        alle_dokumente = QPushButton("Alle Dokumente ansehen  →")
        alle_dokumente.setProperty("class", "secondary")
        self._portal_button_stylen(alle_dokumente)
        alle_dokumente.clicked.connect(lambda: self._portal_oeffnen(1))
        dbox.addWidget(alle_dokumente, 0, Qt.AlignRight)
        tag_und_dokumente = QHBoxLayout()
        tag_und_dokumente.setSpacing(12)
        tag_und_dokumente.addWidget(gb, 2)
        tag_und_dokumente.addWidget(dokumente, 1)
        v.addLayout(tag_und_dokumente)

        # ---------------- Mitte: Urlaub | Dienstplan ----------------
        mitte = QHBoxLayout()
        mitte.setSpacing(14)

        gb2, v2 = self._portal_card("Urlaub und Abwesenheit")
        saldo_row = QHBoxLayout()
        saldo_row.setSpacing(10)
        self.lbl_saldo_anspruch = QLabel("–")
        self.lbl_saldo_genommen = QLabel("–")
        self.lbl_saldo_rest = QLabel("–")
        for wlbl, text in ((self.lbl_saldo_anspruch, "Anspruch"),
                           (self.lbl_saldo_genommen, "Genommen"),
                           (self.lbl_saldo_rest, "Verbleibend")):
            saldo_row.addWidget(self._portal_saldo_box(wlbl, text))
        v2.addLayout(saldo_row)

        lbl_art = QLabel("Art")
        lbl_art.setStyleSheet("color:palette(placeholder-text); font-size:12px;")
        v2.addWidget(lbl_art)
        self.pu_typ = _Segment(("urlaub", "krank", "sonstige"))
        v2.addWidget(self.pu_typ)
        fr2 = QHBoxLayout()
        col_von = QVBoxLayout()
        col_von.addWidget(QLabel("Von"))
        self.pu_von = DatumIsoFeld()
        col_von.addWidget(self.pu_von)
        col_bis = QVBoxLayout()
        col_bis.addWidget(QLabel("Bis"))
        self.pu_bis = DatumIsoFeld()
        col_bis.addWidget(self.pu_bis)
        fr2.addLayout(col_von)
        fr2.addLayout(col_bis)
        v2.addLayout(fr2)
        self.pu_halb = QCheckBox("Halbe Tage möglich")
        v2.addWidget(self.pu_halb)
        self.lbl_portal_werktage = QLabel("Wähle Start- und Enddatum.")
        self.lbl_portal_werktage.setStyleSheet("color:palette(placeholder-text); font-size:12px;")
        v2.addWidget(self.lbl_portal_werktage)
        self.pu_von.changed.connect(self._portal_werktage_update)
        self.pu_bis.changed.connect(self._portal_werktage_update)
        b_antrag = QPushButton("Antrag stellen")
        b_antrag.setEnabled(False)
        b_antrag.clicked.connect(self._portal_antrag)
        self.b_portal_antrag = b_antrag
        v2.addWidget(b_antrag)
        lbl_antraege = QLabel("Meine Anträge")
        lbl_antraege.setStyleSheet(
            "color:palette(link); font-size:13px; font-weight:600; margin-top:8px;")
        v2.addWidget(lbl_antraege)
        self.portal_antrag_tree = QTreeWidget()
        self.portal_antrag_tree.setColumnCount(5)
        self.portal_antrag_tree.setHeaderLabels(
            ["Art", "Zeitraum", "Tage", "Status", ""])
        self.portal_antrag_tree.setRootIsDecorated(False)
        v2.addWidget(self.portal_antrag_tree, 1)
        self.b_portal_antrag_zurueck = QPushButton("Antrag zurückziehen")
        self.b_portal_antrag_zurueck.setProperty("class", "secondary")
        self.b_portal_antrag_zurueck.clicked.connect(self._portal_antrag_zurueck)
        v2.addWidget(self.b_portal_antrag_zurueck, 0, Qt.AlignRight)
        self._portal_antragsformular_card = gb2
        self._portal_antrag_id = None
        self._portal_antrag_original = None
        self._portal_antrag_neu_aktiv = False
        self._portal_antrag_laden = False
        self.pu_bemerkung = QTextEdit()
        self.pu_bemerkung.setPlaceholderText("Bemerkung zum Antrag (optional)")
        self.pu_bemerkung.setMaximumHeight(88)
        v2.addWidget(self.pu_bemerkung)
        self.portal_antrag_status = QLabel("Links einen Antrag auswählen oder einen neuen Antrag beginnen.")
        self.portal_antrag_status.setWordWrap(True)
        v2.addWidget(self.portal_antrag_status)
        v2.removeWidget(self.b_portal_antrag)
        v2.addWidget(self.b_portal_antrag)
        v2.removeWidget(lbl_antraege)
        lbl_antraege.hide()
        v2.removeWidget(self.portal_antrag_tree)
        v2.removeWidget(self.b_portal_antrag_zurueck)
        liste, liste_lay = self._portal_card("Meine Anträge")
        tools = QHBoxLayout()
        self.b_portal_antrag_neu = QPushButton("Neuer Antrag")
        self.b_portal_antrag_neu.clicked.connect(self._portal_antrag_neu)
        self.b_portal_antrag_bearbeiten = QPushButton("Antrag bearbeiten")
        self.b_portal_antrag_bearbeiten.clicked.connect(self._portal_antrag_details)
        tools.addWidget(self.b_portal_antrag_neu)
        tools.addWidget(self.b_portal_antrag_bearbeiten)
        liste_lay.addLayout(tools)
        liste_lay.addWidget(self.portal_antrag_tree, 1)
        liste_lay.addWidget(self.b_portal_antrag_zurueck)
        self.portal_antrag_tree.itemSelectionChanged.connect(self._portal_antrag_details)
        self.portal_antrag_tree.itemDoubleClicked.connect(self._portal_antrag_details)
        self.pu_halb.toggled.connect(self._portal_werktage_update)
        self.pu_typ.changed.connect(self._portal_werktage_update)
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(liste)
        split.addWidget(gb2)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([620, 420])
        self.portal_antrag_splitter = split
        self._portal_antragsformular_card = split
        self._portal_antrag_felder = (self.pu_typ, self.pu_von, self.pu_bis, self.pu_halb, self.pu_bemerkung)
        for feld in self._portal_antrag_felder:
            feld.setEnabled(False)

        gb4, v4 = self._portal_card("Mein Dienstplan")
        kopf_row = QHBoxLayout()
        b_kw_prev = QPushButton("‹")
        b_kw_prev.setFixedWidth(36)
        b_kw_prev.clicked.connect(lambda: self._portal_kw_wechseln(-1))
        b_kw_next = QPushButton("›")
        b_kw_next.setFixedWidth(36)
        b_kw_next.clicked.connect(lambda: self._portal_kw_wechseln(1))
        self.lbl_portal_kw = QLabel("KW –")
        self.lbl_portal_kw.setStyleSheet("font-weight:600;")
        kopf_row.addWidget(self.lbl_portal_kw, 0, Qt.AlignLeft)
        kopf_row.addStretch(1)
        kopf_row.addWidget(b_kw_prev)
        kopf_row.addWidget(b_kw_next)
        v4.addLayout(kopf_row)
        self._portal_plan_offset = 0
        self._portal_tage = []
        raster = QGridLayout()
        raster.setSpacing(8)
        for i in range(7):
            tag_frame = QFrame()
            tag_frame.setObjectName(f"portalTag{i}")
            # Nur Eigenschaften dieses Frames setzen. Verschachtelte
            # objektbezogene QSS-Selektoren wurden von Qt wiederholt
            # als ungültig gemeldet (portalTag0 … portalTag6).
            tag_frame.setStyleSheet(
                "background-color: palette(base); border: 1px solid palette(mid); "
                "border-radius: 6px;")
            tv = QVBoxLayout(tag_frame)
            tv.setContentsMargins(8, 6, 8, 6)
            tv.setSpacing(4)
            head = QLabel(_W_TAGE[i][:2])
            head.setStyleSheet("color:palette(placeholder-text); font-size:12px;"
                               "background:transparent;")
            datum_lbl = QLabel("")
            datum_lbl.setStyleSheet("color:palette(placeholder-text); font-size:12px;"
                                    "background:transparent;")
            schicht_lbl = QLabel("")
            schicht_lbl.setStyleSheet("color:palette(link); font-size:12px;"
                                      "background:transparent; font-weight:600;"
                                      "font-family:'IBM Plex Mono',Consolas,"
                                      "monospace;")
            schicht_lbl.setWordWrap(True)
            b_wunsch_tag = QPushButton("+ Wunsch")
            b_wunsch_tag.setProperty("class", "secondary")
            b_wunsch_tag.setToolTip("Wunschzeit für diesen Tag einreichen")
            b_wunsch_tag.clicked.connect(
                lambda _, ix=i: self._portal_wunsch_formular(ix))
            tv.addWidget(head)
            tv.addWidget(datum_lbl)
            tv.addWidget(schicht_lbl, 1)
            tv.addWidget(b_wunsch_tag)
            raster.addWidget(tag_frame, 0, i)
            self._portal_tage.append({
                "frame": tag_frame, "head": head, "datum": datum_lbl,
                "schicht": schicht_lbl, "btn": b_wunsch_tag})
        v4.addLayout(raster)
        # Wunsch-Formular (pro Tag geöffnet, von/bis/notiz)
        self.lbl_portal_wunsch_ziel = QLabel("")
        self.lbl_portal_wunsch_ziel.setStyleSheet(
            "color:palette(placeholder-text); font-size:12px;")
        wform = QHBoxLayout()
        col_wv = QVBoxLayout()
        col_wv.addWidget(QLabel("Von"))
        self.pw_von = ZeitEingabe()
        self.pw_von.setPlaceholderText("HHMM · z. B. 0930")
        col_wv.addWidget(self.pw_von)
        col_wb = QVBoxLayout()
        col_wb.addWidget(QLabel("Bis"))
        self.pw_bis = ZeitEingabe()
        self.pw_bis.setPlaceholderText("HHMM · z. B. 0930")
        col_wb.addWidget(self.pw_bis)
        col_wn = QVBoxLayout()
        col_wn.addWidget(QLabel("Notiz (optional)"))
        self.pw_notiz = QLineEdit()
        self.pw_notiz.setPlaceholderText("z. B. Spätdienst lieber")
        col_wn.addWidget(self.pw_notiz)
        b_wunsch = QPushButton("Wunsch einreichen")
        b_wunsch.clicked.connect(self._portal_wunsch)
        self.b_wunsch_abbrechen = QPushButton("Abbrechen")
        self.b_wunsch_abbrechen.setProperty("class", "secondary")
        self.b_wunsch_abbrechen.clicked.connect(
            self._portal_wunsch_formular_zu)
        wform.addLayout(col_wv)
        wform.addLayout(col_wb)
        wform.addLayout(col_wn, 1)
        wform.addWidget(b_wunsch)
        wform.addWidget(self.b_wunsch_abbrechen)
        self.pw_tag = QComboBox()          # Datenhalter für den Zieltag
        self.pw_tag.addItems(_W_TAGE)
        self.pw_tag.hide()
        self._portal_wunsch_widget = QWidget()
        wv = QVBoxLayout(self._portal_wunsch_widget)
        wv.setContentsMargins(0, 0, 0, 0)
        wv.addWidget(self.lbl_portal_wunsch_ziel)
        wv.addLayout(wform)
        wsum = QLabel("")
        wsum.hide()
        wv.addWidget(wsum)
        self._portal_wunsch_widget.hide()
        v4.addWidget(self._portal_wunsch_widget)
        self.lbl_portal_plan_hint = QLabel(
            "Tipp: Klicke bei einem Tag auf „+ Wunsch“, um eine "
            "Wunschzeit einzureichen.")
        self.lbl_portal_plan_hint.setStyleSheet(
            "color:palette(placeholder-text); font-size:12px;")
        v4.addWidget(self.lbl_portal_plan_hint)
        lbl_w = QLabel("Meine Wünsche")
        lbl_w.setStyleSheet(
            "color:palette(link); font-size:13px; font-weight:600; margin-top:8px;")
        v4.addWidget(lbl_w)
        self.portal_wunsch_tree = QTreeWidget()
        self.portal_wunsch_tree.setColumnCount(6)
        self.portal_wunsch_tree.setHeaderLabels(
            ["KW", "Tag", "Zeit", "Notiz", "Status", ""])
        self.portal_wunsch_tree.setRootIsDecorated(False)
        self.portal_wunsch_tree.itemDoubleClicked.connect(
            lambda *_: self._portal_wunsch_storno())
        v4.addWidget(self.portal_wunsch_tree, 1)
        b_wunsch_storno = QPushButton("Zurückziehen")
        b_wunsch_storno.setProperty("class", "secondary")
        b_wunsch_storno.clicked.connect(self._portal_wunsch_storno)
        v4.addWidget(b_wunsch_storno, 0, Qt.AlignRight)
        self._portal_dienstplan_card = gb4

        # Dieselben echten Dienstplandaten wie auf "Meine Wünsche", aber
        # als gut lesbarer, direkt aufrufbarer Wochenkalender im Dashboard.
        plan_karte, pk = self._portal_card("Mein Dienstplan")
        plan_kopf = QHBoxLayout()
        plan_kopf.setSpacing(7)
        self.portal_dash_kw_label = QLabel("Diese Woche")
        self.portal_dash_kw_label.setStyleSheet(
            "color:palette(text); font-weight:600; font-size:13px;")
        plan_kopf.addWidget(self.portal_dash_kw_label)
        plan_kopf.addStretch(1)
        for label, handler, tooltip in (
                ("‹", lambda: self._portal_dashboard_woche_wechseln(-1), "Vorherige Woche"),
                ("Heute", lambda: self._portal_dashboard_woche_wechseln(0), "Aktuelle Woche"),
                ("›", lambda: self._portal_dashboard_woche_wechseln(1), "Nächste Woche")):
            b = QPushButton(label)
            b.setProperty("class", "secondary")
            b.setFixedHeight(28)
            if label != "Heute":
                b.setFixedWidth(32)
            self._portal_button_stylen(b)
            b.setToolTip(tooltip)
            b.clicked.connect(handler)
            plan_kopf.addWidget(b)
        pk.addLayout(plan_kopf)
        self._portal_dashboard_offset = 0
        wochentage = QWidget()
        tage_lay = QHBoxLayout(wochentage)
        tage_lay.setContentsMargins(0, 0, 0, 0)
        tage_lay.setSpacing(8)
        self.portal_dash_tage = []
        for ix, name in enumerate(_W_TAGE):
            cell = QFrame()
            cell.setObjectName("portalDienstplanTag")
            cell.setMinimumWidth(92)
            cell.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            col = QVBoxLayout(cell)
            col.setContentsMargins(11, 9, 11, 9)
            col.setSpacing(6)
            head = QLabel(name[:2].upper())
            head.setStyleSheet("font-size:10px; font-weight:700; color:palette(placeholder-text);")
            datum = QLabel("--.--.")
            datum.setStyleSheet("font-size:13px; font-weight:600; color:palette(text);")
            zeiten = QLabel("Frei")
            zeiten.setWordWrap(True)
            zeiten.setStyleSheet("color:palette(placeholder-text); font-size:12px; font-weight:600;")
            status = QLabel("Kein Dienst")
            status.setStyleSheet("color:palette(placeholder-text); font-size:10px;")
            for item in (head, datum, zeiten, status):
                col.addWidget(item)
            col.addStretch(1)
            tage_lay.addWidget(cell, 1)
            self.portal_dash_tage.append(dict(frame=cell, head=head, datum=datum,
                                             zeiten=zeiten, status=status))
        self.portal_dash_scroll = QScrollArea()
        self.portal_dash_scroll.setWidget(wochentage)
        self.portal_dash_scroll.setWidgetResizable(True)
        self.portal_dash_scroll.setFrameShape(QFrame.NoFrame)
        self.portal_dash_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.portal_dash_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.portal_dash_scroll.setFixedHeight(127)
        pk.addWidget(self.portal_dash_scroll)
        plan_foot = QHBoxLayout()
        self.portal_dash_plan_hinweis = QLabel("Dienstplan wird geladen …")
        self.portal_dash_plan_hinweis.setStyleSheet("font-size:11px; color:palette(placeholder-text);")
        plan_foot.addWidget(self.portal_dash_plan_hinweis)
        plan_foot.addStretch(1)
        b_plan = QPushButton("Dienstplan und Wünsche  →")
        b_plan.setProperty("class", "secondary")
        self._portal_button_stylen(b_plan)
        b_plan.clicked.connect(self._portal_dashboard_dienstplan_oeffnen)
        plan_foot.addWidget(b_plan)
        pk.addLayout(plan_foot)
        v.addWidget(plan_karte)

        # Original-Segmentwahl ist ein Schnelleinstieg in genau dasselbe
        # Antragsformular; im Dashboard entsteht bewusst kein zweites Formular.
        anfragen, qv = self._portal_card("Abwesenheit beantragen")
        qrow = QHBoxLayout()
        qrow.setSpacing(14)
        self.portal_dash_abwesenheit = _Segment(("urlaub", "krank", "sonstige"))
        self.portal_dash_abwesenheit.setAccessibleName("Art der Abwesenheit")
        self.portal_dash_abwesenheit.setMinimumWidth(320)
        qrow.addWidget(self.portal_dash_abwesenheit, 2)
        qrow.addStretch(1)
        self.portal_dash_antrag_btn = QPushButton("Antrag vorbereiten   →")
        self.portal_dash_antrag_btn.setEnabled(False)
        self._portal_button_stylen(self.portal_dash_antrag_btn, primar=True)
        self.portal_dash_antrag_btn.clicked.connect(self._portal_dashboard_antrag_vorbereiten)
        qrow.addWidget(self.portal_dash_antrag_btn)
        qv.addLayout(qrow)
        v.addWidget(anfragen)
        # Das erste Portalblatt ist bewusst eine kompakte Übersicht.
        # Die umfangreichen Antrags- und Wunschformulare werden auf eigenen
        # unteren Portalblättern angezeigt, statt alles untereinander zu stapeln.
        # Statusüberblick: Anträge und Wünsche erscheinen nur als kurze
        # Zusammenfassung. Die kompletten Listen stehen auf den Detailseiten.
        status_row = QHBoxLayout()
        status_row.setSpacing(12)
        self.portal_ueberblick_antraege, av = self._portal_card("Meine Anträge")
        self.portal_ueberblick_antraege.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.portal_antraege_kurz = QLabel("Keine Anträge vorhanden")
        self.portal_antraege_kurz.setWordWrap(True)
        self.portal_antraege_kurz.setStyleSheet("color:palette(text); font-size:12px;")
        av.addWidget(self.portal_antraege_kurz)
        zu_antraegen = QPushButton("Anträge ansehen  →")
        zu_antraegen.setProperty("class", "secondary")
        self._portal_button_stylen(zu_antraegen)
        zu_antraegen.clicked.connect(lambda: self._portal_oeffnen(2))
        av.addWidget(zu_antraegen, 0, Qt.AlignRight)
        status_row.addWidget(self.portal_ueberblick_antraege, 1)
        self.portal_ueberblick_wuensche, wv = self._portal_card("Meine Wünsche")
        self.portal_ueberblick_wuensche.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.portal_wuensche_kurz = QLabel("Keine Wünsche vorhanden")
        self.portal_wuensche_kurz.setWordWrap(True)
        self.portal_wuensche_kurz.setStyleSheet("color:palette(text); font-size:12px;")
        wv.addWidget(self.portal_wuensche_kurz)
        zu_wuenschen = QPushButton("Wünsche ansehen  →")
        zu_wuenschen.setProperty("class", "secondary")
        self._portal_button_stylen(zu_wuenschen)
        zu_wuenschen.clicked.connect(lambda: self._portal_oeffnen(3))
        wv.addWidget(zu_wuenschen, 0, Qt.AlignRight)
        status_row.addWidget(self.portal_ueberblick_wuensche, 1)
        v.addLayout(status_row)
        # Keine zweite KPI-Reihe: Anträge/Wünsche und Schichten haben bereits
        # jeweils einen eigenen, aussagekräftigen Bereich im Dashboard.
        v.addStretch(1)

        # ---------------- Karte 3: Lohnabrechnungen ----------------
        gb5, v5 = self._portal_card("Meine Lohnabrechnungen")
        self.portal_lohn_tree = QTreeWidget()
        self.portal_lohn_tree.setColumnCount(5)
        self.portal_lohn_tree.setHeaderLabels(
            ["Monat", "Brutto", "Netto", "Status", "PDF"])
        self.portal_lohn_tree.setRootIsDecorated(False)
        self.portal_lohn_tree.itemDoubleClicked.connect(
            self._portal_lohn_pdf)
        v5.addWidget(self.portal_lohn_tree, 1)
        v5.addWidget(QLabel("Doppelklick öffnet die Abrechnung als PDF "
                            "(freigegebene/abgeschlossene Monate)."))
        self._portal_lohn_dokumente_card = gb5
        # Rechte-Feinsteuerung des Portals (Session-abhängig):
        # - akt_personal_zeit: Zeit-Sektion (Kommen/Pause/Gehen)
        # - akt_personal_plan: Wunsch-Einreichung im Dienstplan
        # - akt_lohn: Lohnabrechnungs-Abruf
        # Urlaub (beantragen/ansehen) bleibt allen Konten zugänglich.
        self.portal_gruppe_zeit = gb
        self.portal_gruppe_lohn = gb5
        self.b_wunsch_einreichen = b_wunsch
        gb.setVisible(self._darf("akt_personal_zeit"))
        gb5.setVisible(self._darf("akt_lohn"))
        b_wunsch.setVisible(self._darf("akt_personal_plan"))
        self._portal_dashboard_page = wrap_in_scroll(w)
        self._portal_dashboard_page.setProperty("glasScrollInhalt", True)

    def _build_portal_hub(self):
        w = QWidget()
        w.setStyleSheet("QWidget { font-size:13px; }")
        v = QVBoxLayout(w)
        v.setSpacing(14)

        docs, vd = self._portal_card("Meine Dokumente")
        vd.addWidget(QLabel("Stundenzettel und Lohnabrechnungen pro Monat schnell öffnen."))
        doc_row = QHBoxLayout()
        self.portal_dok_typ = QComboBox()
        self.portal_dok_typ.addItems(["Stundenzettel", "Lohnabrechnung"])
        doc_row.addWidget(self.portal_dok_typ)
        self.portal_dok_prev = QPushButton("‹")
        self.portal_dok_prev.setFixedWidth(36)
        self.portal_dok_prev.clicked.connect(lambda: self._portal_dokument_monat_wechseln(-1))
        doc_row.addWidget(self.portal_dok_prev)
        self.portal_dok_monat = DatumIsoFeld()
        self.portal_dok_monat.setText(date.today().replace(day=1).isoformat())
        doc_row.addWidget(self.portal_dok_monat, 1)
        self.portal_dok_next = QPushButton("›")
        self.portal_dok_next.setFixedWidth(36)
        self.portal_dok_next.clicked.connect(lambda: self._portal_dokument_monat_wechseln(1))
        doc_row.addWidget(self.portal_dok_next)
        self.portal_dok_oeffnen = QPushButton("Dokument öffnen")
        self.portal_dok_oeffnen.clicked.connect(self._portal_dokument_oeffnen)
        doc_row.addWidget(self.portal_dok_oeffnen)
        vd.addLayout(doc_row)
        self.portal_dok_hinweis = QLabel("")
        self.portal_dok_hinweis.setStyleSheet("color:palette(placeholder-text); font-size:12px;")
        vd.addWidget(self.portal_dok_hinweis)
        self.portal_dok_tree = QTreeWidget()
        self.portal_dok_tree.setColumnCount(3)
        self.portal_dok_tree.setHeaderLabels(["Dokument", "Monat", "Status"])
        self.portal_dok_tree.setRootIsDecorated(False)
        self.portal_dok_tree.itemDoubleClicked.connect(lambda *_: self._portal_dokument_oeffnen())
        vd.addWidget(self.portal_dok_tree, 1)
        self._portal_dokumente_card = docs

    def _build_portal_navigation(self):
        """Excel-/Dashboard-ähnliche Navigation UNTEN im Portal.

        Die Seiten gehören zu EINER Personal-Unterseite. Damit bleibt die
        Leiste auch im RibbonShell-Unterseitenmodus tatsächlich sichtbar.
        """
        host = QWidget()
        host.setObjectName("mitarbeiterPortalHost")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.portal_stack = QStackedWidget(host)
        self.portal_stack.addWidget(self._portal_dashboard_page)

        def seite(*karten):
            panel = QWidget()
            box = QVBoxLayout(panel)
            box.setContentsMargins(14, 12, 14, 10)
            box.setSpacing(14)
            for karte in karten:
                box.addWidget(karte)
            box.addStretch(1)
            scroll = wrap_in_scroll(panel)
            scroll.setProperty("glasScrollInhalt", True)
            return scroll

        self.portal_stack.addWidget(seite(
            self._portal_dokumente_card, self._portal_lohn_dokumente_card))
        self.portal_stack.addWidget(seite(self._portal_antragsformular_card))
        self.portal_stack.addWidget(seite(self._portal_dienstplan_card))
        lay.addWidget(self.portal_stack, 1)

        nav = QFrame(host)
        nav.setObjectName("personalPortalTabHost")
        nav.setStyleSheet('QFrame#personalPortalTabHost {border-top:1px solid palette(mid);}')
        nav_lay = QHBoxLayout(nav)
        nav.setFixedHeight(25)
        nav_lay.setContentsMargins(7, 0, 7, 0)
        nav_lay.setSpacing(2)
        self.portal_wechsler = QTabBar(nav)
        self.portal_wechsler.setObjectName("personalPortalTabs")
        self.portal_wechsler.setShape(QTabBar.RoundedSouth)
        self.portal_wechsler.setDrawBase(False)
        self.portal_wechsler.setExpanding(False)
        self.portal_wechsler.setUsesScrollButtons(True)
        self.portal_wechsler.setElideMode(Qt.ElideNone)
        self.portal_wechsler.setFixedHeight(23)
        self.portal_wechsler.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.portal_wechsler.setStyleSheet(
            "QTabBar#personalPortalTabs {background:transparent;}"
            "QTabBar#personalPortalTabs::tab {color:palette(text);"
            "border:1px solid palette(mid);padding:1px 11px;min-width:0px;"
            "font-size:11px;margin-right:2px;border-top-left-radius:4px;border-top-right-radius:4px;}"
            "QTabBar#personalPortalTabs::tab:selected {background:palette(highlight);"
            "color:palette(highlighted-text);border-color:palette(link);}"
            "QTabBar#personalPortalTabs::tab:hover:!selected {color:palette(text);}")
        for titel in ('Übersicht', 'Meine Dokumente', 'Meine Anträge',
                      'Meine Wünsche'):
            self.portal_wechsler.addTab(titel)
        self.portal_wechsler.currentChanged.connect(self._portal_tab_gewechselt)
        nav_lay.addWidget(self.portal_wechsler, 1)
        lay.addWidget(nav)
        self._portal_host = host
        self.sub.addTab(host, "Mein Portal")

    def _portal_tab_gewechselt(self, index):
        if 0 <= index < self.portal_stack.count():
            self.portal_stack.setCurrentIndex(index)
            shell = getattr(self.app, "tabs", None) if self.app else None
            zustand = getattr(shell, "zustand_aktualisieren", None)
            if callable(zustand):
                zustand()

    def _portal_oeffnen(self, index=0):
        if self._management_modus:
            self.ansicht_wechseln(False)
        self.zeige_unterseite("Mein Portal")
        self.portal_wechsler.setCurrentIndex(index)

    # -------------------------------------------------- Portal-Dashboard
    def _portal_dashboard_woche_wechseln(self, delta):
        if delta == 0:
            self._portal_dashboard_offset = 0
        else:
            self._portal_dashboard_offset = getattr(self, "_portal_dashboard_offset", 0) + int(delta)
        self._portal_dashboard_dienstplan_aktualisieren()

    def _portal_dashboard_dienstplan_oeffnen(self):
        """Detailansicht zeigt dieselbe Kalenderwoche wie die Übersicht."""
        self._portal_plan_offset = getattr(self, "_portal_dashboard_offset", 0)
        self._portal_oeffnen(3)
        self.refresh_portal()

    def _portal_dashboard_antrag_vorbereiten(self):
        """Übernimmt die Schnellwahl ins bestehende Formular (kein Duplikat)."""
        if not self._portal_mitarbeiter():
            return QMessageBox.information(
                self, "Antrag", "Bitte zuerst das Benutzerkonto einem Mitarbeiter zuordnen.")
        self._portal_antrag_neu()
        self.pu_typ.setCurrentText(self.portal_dash_abwesenheit.currentText())
        self._portal_oeffnen(2)
        self.pu_von.auswahl.setFocus()

    @staticmethod
    def _portal_letzte_abrechnung(mitarbeiter):
        """Nur eigene, bereits freigegebene Monatsabrechnungen berücksichtigen."""
        if not mitarbeiter:
            return None
        nummer = str(mitarbeiter.get("persnr") or "")
        monate = []
        for lauf in _daten.load_laeufe():
            if str(lauf.get("status") or "") not in (
                    _lauf.STATUS_FREIGEGEBEN, _lauf.STATUS_ABGESCHLOSSEN):
                continue
            try:
                jahr = int(lauf.get("jahr") or 0)
            except (ValueError, TypeError):
                continue
            for abr in lauf.get("abrechnungen", []):
                if str(abr.get("persnr")) != nummer:
                    continue
                try:
                    monat = int(abr.get("monat") or lauf.get("monat") or 0)
                except (ValueError, TypeError):
                    continue
                if 2000 <= jahr <= 2100 and 1 <= monat <= 12:
                    monate.append((jahr, monat))
        return max(monate) if monate else None

    def _portal_aktueller_stundenzettel_oeffnen(self):
        """Die Dashboard-Verknüpfung meint immer den aktuellen Monat.

        Ein im Dokumenten-Tab ausgewählter älterer Monat darf diesen
        direkten Schnellzugriff nicht unbemerkt verändern.
        """
        m = self._portal_mitarbeiter()
        if not m:
            return QMessageBox.information(
                self, "Stundenzettel", "Bitte zuerst das Benutzerkonto einem Mitarbeiter zuordnen.")
        self._stundenzettel_erstellen(
            m.get("persnr"), date.today().replace(day=1), portal=True)

    def _portal_aktuelle_abrechnung_oeffnen(self):
        """Öffnet ausschließlich die eigene, aktuellste freigegebene PDF."""
        mitarbeiter = self._portal_mitarbeiter()
        if not mitarbeiter or not self._darf("akt_lohn"):
            return QMessageBox.information(self, "Lohnabrechnung",
                                           "Für dieses Dokument fehlt die Berechtigung.")
        zeitraum = self._portal_letzte_abrechnung(mitarbeiter)
        if zeitraum is None:
            return QMessageBox.information(self, "Lohnabrechnung",
                                           "Es liegt noch keine freigegebene Abrechnung vor.")
        jahr, monat = zeitraum
        self.portal_dok_monat.setText(date(jahr, monat, 1).isoformat())
        self.portal_dok_typ.setCurrentText("Lohnabrechnung")
        self._portal_dokument_oeffnen()

    def _portal_dashboard_dienstplan_aktualisieren(self):
        """Live-Wochenplan nur aus den Schichten des angemeldeten Mitarbeiters."""
        if not hasattr(self, "portal_dash_tage"):
            return
        heute = date.today()
        montag = self._portal_woche_montag(getattr(self, "_portal_dashboard_offset", 0))
        sonntag = montag + timedelta(days=6)
        iso = montag.isocalendar()
        self.portal_dash_kw_label.setText(
            f"KW {iso.week} · {montag.strftime('%d.%m.')}–{sonntag.strftime('%d.%m.%Y')}"
            + (" · diese Woche" if self._portal_dashboard_offset == 0 else ""))
        mitarbeiter = self._portal_mitarbeiter()
        belegungen = {}
        if mitarbeiter:
            for schicht in _daten.load_schichten():
                if str(schicht.get("persnr")) != str(mitarbeiter.get("persnr")):
                    continue
                try:
                    if (int(schicht.get("jahr") or 0), int(schicht.get("kw") or 0)) != (iso.year, iso.week):
                        continue
                    tag = int(schicht.get("wochentag", -1))
                except (TypeError, ValueError):
                    continue
                if 0 <= tag <= 6:
                    belegungen.setdefault(tag, []).append(schicht)
        anzahl = 0
        for i, zelle in enumerate(self.portal_dash_tage):
            tag = montag + timedelta(days=i)
            eintraege = belegungen.get(i, [])
            anzahl += len(eintraege)
            ist_heute = tag == heute
            zelle["frame"].setProperty("portalHeute", ist_heute)
            zelle["frame"].setStyleSheet(
                "QFrame#portalDienstplanTag {"
                f"border:1px solid {'palette(link)' if ist_heute else 'palette(mid)'};"
                "border-radius:8px;}"
                "QFrame#portalDienstplanTag QLabel {background:transparent;border:none;}")
            zelle["datum"].setText(tag.strftime("%d.%m."))
            zelle["zeiten"].setText(
                "\n".join(f"{s.get('von') or '–'}–{s.get('bis') or '–'}"
                          for s in eintraege) if eintraege else "Frei")
            zelle["zeiten"].setStyleSheet(
                "font-size:12px; font-weight:600;"
                + ("color:palette(link);" if eintraege else "color:palette(text);"))
            zelle["status"].setText("HEUTE · Dienst" if ist_heute and eintraege
                                   else "HEUTE · Frei" if ist_heute
                                   else "Eingeteilt" if eintraege else "Kein Dienst")
        if not mitarbeiter:
            self.portal_dash_plan_hinweis.setText(
                "Dein Wochenplan erscheint, sobald ein Mitarbeiterkonto zugeordnet ist.")
        elif anzahl:
            self.portal_dash_plan_hinweis.setText(
                f"{anzahl} {'Schicht' if anzahl == 1 else 'Schichten'} in dieser Kalenderwoche")
        else:
            self.portal_dash_plan_hinweis.setText("Für diese Woche sind keine Dienste eingetragen.")

    def _portal_dashboard_aktualisieren(self, mitarbeiter, heute, darf_lohn):
        """Schnellaktionen/Überschrift immer anhand des angemeldeten Kontos."""
        if not hasattr(self, "portal_dash_willkommen"):
            return
        if mitarbeiter:
            name = (str(mitarbeiter.get("vorname") or "").strip()
                    or str(mitarbeiter.get("name") or "").strip().split(" ")[0]
                    or "zurück")
            self.portal_dash_willkommen.setText(f"Willkommen zurück, {name}!")
            self.portal_dash_firma.setText(
                (self._mitarbeiter_unternehmen(mitarbeiter) or "MITARBEITERPORTAL").upper())
            self.portal_dash_untertitel.setText(
                f"{_W_TAGE[heute.weekday()]}, {heute.strftime('%d.%m.%Y')}  ·  Dein persönlicher Überblick")
        else:
            self.portal_dash_willkommen.setText("Dein Arbeitstag auf einen Blick")
            self.portal_dash_untertitel.setText(
                "Dienstplan und Dokumente erscheinen nach Zuordnung deines Mitarbeiterkontos.")
            self.portal_dash_firma.setText("MITARBEITERPORTAL")
        self.portal_dash_antrag_btn.setEnabled(bool(mitarbeiter))
        self.portal_dash_stunden_btn.setEnabled(bool(mitarbeiter))
        self.portal_dash_stunden_info.setText(
            "Stundenzettel · " + heute.strftime("%m.%Y") if mitarbeiter
            else "Monatlicher Arbeitszeitnachweis")
        latest = self._portal_letzte_abrechnung(mitarbeiter) if mitarbeiter and darf_lohn else None
        self.portal_dash_lohn_btn.setVisible(darf_lohn)
        self.portal_dash_lohn_info.setVisible(darf_lohn)
        self.portal_dash_lohn_btn.setEnabled(latest is not None)
        self.portal_dash_lohn_info.setText(
            f"Zuletzt freigegeben · {latest[1]:02d}.{latest[0]}" if latest
            else "Noch keine freigegebene Abrechnung")
        self._portal_dashboard_dienstplan_aktualisieren()

    # -------------------------------------------------- Portal: Helfer
    def _portal_woche_montag(self, offset=None):
        """Montag der angezeigten Woche (offset 0 = aktuelle Woche)."""
        if offset is None:
            offset = getattr(self, "_portal_plan_offset", 0)
        heute = date.today()
        return heute - timedelta(days=heute.weekday()) \
            + timedelta(days=7 * int(offset))

    def _portal_kw_wechseln(self, delta):
        """‹/›-Navigation der Portal-Wochenrasters."""
        self._portal_plan_offset = getattr(self, "_portal_plan_offset", 0) \
            + int(delta)
        self._portal_wunsch_formular_zu()
        self.refresh_portal()

    def _portal_wunsch_formular(self, wochentag_ix):
        """'+ Wunsch' auf einem Tag: Formular mit Ziel-Vorbelegung öffnen."""
        self.pw_tag.setCurrentIndex(int(wochentag_ix))
        m = self._portal_woche_montag()
        ziel = m + timedelta(days=int(wochentag_ix))
        iso = ziel.isocalendar()
        self.lbl_portal_wunsch_ziel.setText(
            f"Wunsch für {_W_TAGE[int(wochentag_ix)]}, "
            f"{ziel.strftime('%d.%m.%Y')} (KW {iso[1]})")
        self._portal_wunsch_widget.setVisible(True)
        self.lbl_portal_plan_hint.setVisible(False)
        self.pw_von.setFocus()

    def _portal_wunsch_formular_zu(self):
        """Wunsch-Formular schließen und leeren."""
        try:
            self._portal_wunsch_widget.setVisible(False)
            self.lbl_portal_plan_hint.setVisible(True)
            self.pw_von.clear()
            self.pw_bis.clear()
            self.pw_notiz.clear()
        except AttributeError:
            pass

    def _portal_wunsch_ziel_datum(self):
        """Ziel-Datum eines Wunsches: Montag der Raster-Woche + Wochentag."""
        return self._portal_woche_montag() + timedelta(
            days=self.pw_tag.currentIndex())

    def _portal_antrag_neu(self):
        self._portal_antrag_laden = True
        self._portal_antrag_id = None
        self._portal_antrag_original = None
        self._portal_antrag_neu_aktiv = True
        with QSignalBlocker(self.portal_antrag_tree):
            self.portal_antrag_tree.clearSelection()
        for feld in self._portal_antrag_felder:
            feld.setEnabled(True)
        self.pu_von.setText("")
        self.pu_bis.setText("")
        self.pu_halb.setChecked(False)
        self.pu_bemerkung.clear()
        self.b_portal_antrag.setText("Antrag einreichen")
        self.b_portal_antrag.setEnabled(bool(self._portal_mitarbeiter()))
        self.portal_antrag_status.setText("Neuer Antrag · Zeitraum und Bemerkung rechts ergänzen.")
        self._portal_antrag_laden = False
        self._portal_werktage_update()

    def _portal_antrag_details(self, *_):
        if self._portal_antrag_laden:
            return
        m = self._portal_mitarbeiter()
        selected = self.portal_antrag_tree.selectedItems()
        if not m or not selected:
            return
        aid = selected[0].data(0, Qt.UserRole)
        original = next((a for a in _daten.load_antraege() if str(a.get("id")) == str(aid)
                         and str(a.get("persnr")) == str(m.get("persnr"))), None)
        if not original:
            return
        self._portal_antrag_laden = True
        self._portal_antrag_neu_aktiv = False
        self._portal_antrag_id = aid
        self._portal_antrag_original = dict(original)
        self.pu_typ.setCurrentText(original.get("typ", "urlaub"))
        self.pu_von.setText(original.get("von", ""))
        self.pu_bis.setText(original.get("bis", ""))
        self.pu_halb.setChecked(original.get("halbe_tage", False))
        self.pu_bemerkung.setPlainText(original.get("bemerkung", ""))
        offen = original.get("status") == _urlaub.STATUS_BEANTRAGT
        for feld in self._portal_antrag_felder:
            feld.setEnabled(offen)
        self.b_portal_antrag.setText("Änderungen speichern")
        self.b_portal_antrag.setEnabled(offen)
        self.portal_antrag_status.setText("Antrag · " + original.get("status", "") +
            (" · Änderungen können gespeichert werden." if offen else " · Nur zur Ansicht."))
        self._portal_antrag_laden = False
        self._portal_werktage_update()

    def _portal_werktage_update(self, *_):
        if getattr(self, "_portal_antrag_laden", False):
            return
        m = self._portal_mitarbeiter()
        von, bis = self.pu_von.text().strip(), self.pu_bis.text().strip()
        if von and not bis:
            self.pu_bis.setText(von)
            bis = von
        rest = getattr(self, "_portal_saldo_rest", 0)
        self.lbl_saldo_rest.setText(f"{rest:g}")
        self.lbl_saldo_rest.setStyleSheet("font-size:24px; font-weight:600; color:palette(text); background:transparent;")
        try:
            start, ende = date.fromisoformat(von), date.fromisoformat(bis)
        except ValueError:
            self.lbl_portal_werktage.setText("Wähle Start- und Enddatum.")
            return
        if ende < start:
            self.lbl_portal_werktage.setText("Das Enddatum liegt vor dem Startdatum.")
            return
        feiertage = [f for jahr in range(start.year, ende.year + 1)
                     for f in _ft.feiertage(jahr, (m or {}).get("bundesland") or "Nordrhein-Westfalen")]
        tage = _urlaub.antrag_tage({"von": von, "bis": bis, "halbe_tage": self.pu_halb.isChecked()}, feiertag_liste=feiertage)
        self.lbl_portal_werktage.setText(f"{tage:g} Werktage · {start:%d.%m.%Y} bis {ende:%d.%m.%Y}")
        if self._portal_antrag_neu_aktiv and self.pu_typ.currentText() == "urlaub" and m:
            saldo = _urlaub.urlaubssaldo(start.year, _daten.normalisiere_mitarbeiter(dict(m)),
                [a for a in _daten.load_antraege() if str(a.get("von", "")).startswith(str(start.year))],
                feiertag_liste=feiertage)
            rest = saldo["rest"]
            self.lbl_saldo_rest.setText(f"{rest:g} − {tage:g} = {rest-tage:g}")
            self.lbl_saldo_rest.setStyleSheet("font-size:24px; font-weight:600; color:#e9be55; background:transparent;")

    def _portal_pause_toggle(self):
        """PAUSE-Button: startet oder beendet die Pause (je Zustand)."""
        if not self._darf("akt_personal_zeit"):
            return QMessageBox.information(
                self, "Keine Berechtigung",
                "Für Zeitbuchungen (Kommen/Gehen/Pause) fehlt Ihnen "
                "das Recht 'Zeitbuchungen'.")
        m = self._portal_mitarbeiter()
        if not m:
            return QMessageBox.information(
                self, "Stempeluhr",
                "Ihrem Benutzerkonto ist kein Mitarbeiter zugeordnet.")
        pause_offen = any(
            z for z in _daten.load_zeiten()
            if str(z.get("persnr")) == str(m.get("persnr"))
            and not z.get("bis")
            and (z.get("typ") or "") == "sonstige" and z.get("pause_block"))
        self._pause_umschalten(m, not pause_offen)

    def _portal_antrag(self):
        m = self._portal_mitarbeiter()
        if not m:
            return QMessageBox.information(self, "Antrag", "Ihrem Benutzerkonto ist kein Mitarbeiter zugeordnet.")
        if not (self._portal_antrag_neu_aktiv or self._portal_antrag_id) and not self.pu_von.text():
            return
        werte = {"typ": self.pu_typ.currentText(), "von": self.pu_von.text(),
                 "bis": self.pu_bis.text(), "halbe_tage": self.pu_halb.isChecked(),
                 "bemerkung": self.pu_bemerkung.toPlainText().strip()}
        try:
            PersonalBuchungsService().eigenen_antrag_speichern(m["persnr"], werte,
                self._portal_antrag_id, erwartet=self._portal_antrag_original)
        except (ValueError, PermissionError, DatensatzKonflikt) as exc:
            return QMessageBox.warning(self, "Antrag", str(exc))
        self._portal_antrag_neu_aktiv = False
        self._portal_antrag_id = None
        self._portal_antrag_original = None
        for feld in self._portal_antrag_felder:
            feld.setEnabled(False)
        self.b_portal_antrag.setEnabled(False)
        self.portal_antrag_status.setText("Antrag gespeichert. Links auswählen oder einen neuen Antrag beginnen.")
        self.refresh()

    def _portal_wunsch_ziel_kw(self):
        """Zielwoche eines Wunsches: Woche des Rasters (‹/›-Navigation)."""
        iso = self._portal_wunsch_ziel_datum().isocalendar()
        return iso[0], iso[1]

    def _portal_wunsch(self):
        """Dienstplan-Wunsch des zugeordneten Mitarbeiters einreichen
        (Status 'beantragt'; Verwaltung bestätigt im Dienstplan-Tab).
        Rechte: Wunsch gehört zum Dienstplan (akt_personal_plan)."""
        if not self._darf("akt_personal_plan"):
            return QMessageBox.information(
                self, "Keine Berechtigung",
                "Für Dienstplan-Wünsche fehlt Ihnen das Recht "
                "'Dienstplan bearbeiten'.")
        m = self._portal_mitarbeiter()
        if not m:
            return QMessageBox.information(
                self, "Dienstplan",
                "Ihrem Benutzerkonto ist kein Mitarbeiter zugeordnet.")
        von, bis = self.pw_von.text().strip(), self.pw_bis.text().strip()
        for wert, name in ((von, "Von"), (bis, "Bis")):
            try:
                datetime.strptime(wert, "%H:%M")
            except ValueError:
                return QMessageBox.warning(
                    self, "Dienstplan", f"{name} als HH:MM angeben.")
        jahr, kw = self._portal_wunsch_ziel_kw()
        PersonalBuchungsService().anlegen("plan_wuensche", {
            "persnr": m.get("persnr"), "jahr": jahr, "kw": kw,
            "wochentag": self.pw_tag.currentIndex(), "von": von,
            "bis": bis, "notiz": self.pw_notiz.text().strip(),
            "status": _W_BEANTRAGT,
            "erstellt": datetime.now().isoformat()[:19]},
            beschreibung=f"Portal-Wunsch KW{kw} "
                         f"{_W_TAGE[self.pw_tag.currentIndex()]} {von}–{bis}")
        self.pw_von.clear()
        self.pw_bis.clear()
        self.pw_notiz.clear()
        self._portal_wunsch_formular_zu()
        self.refresh()

    def _portal_wunsch_storno(self):
        m = self._portal_mitarbeiter()
        sel = self.portal_wunsch_tree.selectedItems()
        if not m or not sel:
            return
        wid = sel[0].data(0, Qt.UserRole)
        try:
            PersonalBuchungsService().wunsch_status(
                wid, _W_STORNIERT, persnr=m.get("persnr"))
        except (ValueError, PermissionError, DatensatzKonflikt) as exc:
            return QMessageBox.information(self, "Dienstplan", str(exc))
        self.refresh()

    def _portal_dokument_monat(self):
        feld = getattr(self, "portal_dok_monat", None)
        text = feld.text().strip() if feld is not None else ""
        try:
            d = datetime.strptime(text or date.today().replace(day=1).isoformat(), "%Y-%m-%d").date()
        except ValueError:
            d = date.today().replace(day=1)
        return d.replace(day=1)

    def _portal_dokument_monat_wechseln(self, delta):
        d = self._portal_dokument_monat()
        monat = d.month - 1 + int(delta)
        jahr = d.year + monat // 12
        monat = monat % 12 + 1
        neu = date(jahr, monat, 1)
        self.portal_dok_monat.setText(neu.isoformat())
        self.refresh_portal_hub()

    def _portal_antrag_zurueck(self):
        m = self._portal_mitarbeiter()
        sel = self.portal_antrag_tree.selectedItems()
        if not m or not sel:
            return
        aid = sel[0].data(0, Qt.UserRole)
        original = next((a for a in _daten.load_antraege() if str(a.get("id")) == str(aid)), None)
        if not original or str(original.get("persnr")) != str(m.get("persnr")):
            return
        if str(original.get("status", "")).lower() not in (_urlaub.STATUS_BEANTRAGT, "offen", "beantragt"):
            return QMessageBox.information(self, "Antrag", "Nur offene/beantragte Anträge können zurückgezogen werden.")
        try:
            PersonalBuchungsService().aendern("urlaubsantraege", aid, {"status": "zurückgezogen"})
        except Exception as exc:
            return QMessageBox.warning(self, "Antrag", str(exc))
        self.refresh()

    def _portal_dokument_oeffnen(self):
        m = self._portal_mitarbeiter()
        if not m:
            return QMessageBox.information(self, "Dokumente", "Ihrem Benutzerkonto ist kein Mitarbeiter zugeordnet.")
        if self.portal_dok_typ.currentText() == "Stundenzettel":
            return self._stundenzettel_erstellen(m.get("persnr"), self._portal_dokument_monat(), portal=True)
        if not self._darf("akt_lohn"):
            return QMessageBox.information(self, "Dokumente", "Für Lohnabrechnungen fehlt die Berechtigung.")
        ziel = self._portal_dokument_monat()
        jahr, monat = ziel.year, ziel.month
        # Suche direkt nach der Kombination Benutzer/Jahr/Monat.
        # Ein anderer Mitarbeiter im ersten Abrechnungslauf darf nicht
        # fälschlich verhindern, dass die eigene PDF gefunden wird.
        lauf = a = None
        for kandidat in _daten.load_laeufe():
            if str(kandidat.get("status") or "") not in (
                    _lauf.STATUS_FREIGEGEBEN, _lauf.STATUS_ABGESCHLOSSEN):
                continue
            try:
                if int(kandidat.get("jahr") or 0) != jahr:
                    continue
            except (TypeError, ValueError):
                continue
            for abrechnung in kandidat.get("abrechnungen", []):
                if str(abrechnung.get("persnr")) != str(m.get("persnr")):
                    continue
                try:
                    mnr = int(abrechnung.get("monat") or kandidat.get("monat") or 0)
                except (TypeError, ValueError):
                    continue
                if mnr == monat:
                    lauf, a = kandidat, abrechnung
        
        if not (lauf and a):
            return QMessageBox.information(self, "Dokumente", "Für den gewählten Monat liegt keine freigegebene Lohnabrechnung vor.")
        try:
            pfad = _dok.datev_abrechnung_pdf(dict(a), m, _param.parameter_fuer(int(jahr)), self._firma_fuer_persnr(m.get("persnr")), lauf)
            self.app._open_file(pfad)
        except Exception as exc:
            QMessageBox.warning(self, "Dokument", f"Fehler: {exc}")

    def refresh_portal_hub(self):
        if not hasattr(self, "portal_dok_tree"):
            return
        m = self._portal_mitarbeiter()
        self.portal_dok_tree.clear()
        if not m:
            self.portal_dok_hinweis.setText("Dokumente erscheinen, sobald Ihr Benutzerkonto einem Mitarbeiter zugeordnet ist.")
            return
        firma = self._mitarbeiter_unternehmen(m) or "aktuelles Unternehmen"
        self.portal_dok_hinweis.setText(f"Dokumente für {m.get('name', m.get('persnr'))} · Unternehmen: {firma}")
        monat = self._portal_dokument_monat()
        self.portal_dok_tree.addTopLevelItem(QTreeWidgetItem(["Stundenzettel", monat.strftime("%m.%Y"), "auf Abruf verfügbar"]))
        hat_lohn = False
        for l in _daten.load_laeufe():
            if str(l.get("status", "")) not in (_lauf.STATUS_FREIGEGEBEN, _lauf.STATUS_ABGESCHLOSSEN):
                continue
            for a in l.get("abrechnungen", []):
                if str(a.get("persnr")) != str(m.get("persnr")):
                    continue
                hat_lohn = True
                self.portal_dok_tree.addTopLevelItem(QTreeWidgetItem(["Lohnabrechnung", f"{int(a.get('monat', 0) or 0):02d}.{l.get('jahr', '')}", str(l.get("status", ""))]))
        if not hat_lohn:
            self.portal_dok_tree.addTopLevelItem(QTreeWidgetItem(["Lohnabrechnung", "—", "noch keine freigegebene Abrechnung"]))
    def refresh_portal(self):
        """Portal-Inhalte für den zugeordneten Mitarbeiter aktualisieren
        (Cards-Layout). Die Rechte-Sichtbarkeit (Zeit/Lohn/Wunsch) wird
        hier live nachgeführt (Session kann sich durch Ab-/Anmeldung
        ändern)."""
        m = self._portal_mitarbeiter()
        heute = date.today()
        heute_iso = heute.isoformat()
        darf_zeit = self._darf("akt_personal_zeit")
        darf_lohn = self._darf("akt_lohn")
        darf_plan = self._darf("akt_personal_plan")
        try:
            self.portal_gruppe_zeit.setVisible(darf_zeit)
            self.portal_gruppe_lohn.setVisible(darf_lohn)
            self.b_wunsch_einreichen.setVisible(darf_plan)
            self.b_portal_antrag.setEnabled(bool(m) and bool(self._portal_antrag_neu_aktiv or self._portal_antrag_id))
        except AttributeError:
            pass
        # ---- Zeit heute: Status-Dot, Uhr, Button-Logik ----
        arbeit_offen = pause_offen = None
        netto = 0.0
        if m and darf_zeit:
            zeiten = [z for z in _daten.load_zeiten()
                      if str(z.get("persnr")) == str(m.get("persnr"))
                      and (z.get("datum") == heute_iso or z.get("bis_datum") == heute_iso
                           or not z.get("bis"))]
            arbeit_offen = next((z for z in zeiten if not z.get("bis")
                                 and (z.get("typ") or "") == "arbeit"), None)
            pause_offen = next((z for z in zeiten if not z.get("bis")
                                and (z.get("typ") or "") == "sonstige"
                                and z.get("pause_block")), None)
            netto = round(sum(_zeit.netto_stunden(z) for z in zeiten
                              if z.get("bis")
                              and (z.get("typ") or "arbeit") == "arbeit"), 2)
        try:
            self.lbl_portal_hinweis.setVisible(not m)
            if not m:
                self.lbl_portal_dot.setStyleSheet(
                    "color:palette(placeholder-text); font-size:13px;")
                self.lbl_portal_status.setText("Nicht eingestempelt")
            elif not darf_zeit:
                self.lbl_portal_dot.setStyleSheet(
                    "color:palette(placeholder-text); font-size:13px;")
                self.lbl_portal_status.setText(
                    f"{m.get('name', m['persnr'])} · Zeitbuchungen "
                    "(ohne Berechtigung ausgeblendet)")
            elif pause_offen:
                self.lbl_portal_dot.setStyleSheet(
                    f"color:{GELB}; font-size:13px;")
                self.lbl_portal_status.setText(
                    f"In Pause seit {pause_offen.get('von', '?')} "
                    f"· heute {netto:g} Std.")
            elif arbeit_offen:
                self.lbl_portal_dot.setStyleSheet(
                    f"color:{GRUEN}; font-size:13px;")
                self.lbl_portal_status.setText(
                    f"Eingestempelt seit {arbeit_offen.get('von', '?')} "
                    f"· heute {netto:g} Std.")
            else:
                self.lbl_portal_dot.setStyleSheet(
                    "color:palette(placeholder-text); font-size:13px;")
                self.lbl_portal_status.setText(
                    f"Nicht eingestempelt · heute {netto:g} Std.")
            # Button-Logik wie im Mockup: Kommen nur aus, Pause/Weiter
            # und Gehen nur bei laufender Arbeit.
            self.b_portal_kommen.setEnabled(
                bool(m) and darf_zeit and not arbeit_offen)
            self.b_portal_pause.setEnabled(
                bool(m) and darf_zeit and bool(arbeit_offen))
            self.b_portal_pause.setText(
                "Weiter" if pause_offen else "Pause")
            self.b_portal_gehen.setEnabled(
                bool(m) and darf_zeit and bool(arbeit_offen))
        except AttributeError:
            pass
        # ---- Urlaub: Saldo-Boxen ----
        sal = {"anspruch": 0.0, "genommen": 0.0, "rest": 0.0}
        if m:
            sal = _urlaub.urlaubssaldo(
                heute.year, _daten.normalisiere_mitarbeiter(dict(m)),
                _daten.load_antraege())
        try:
            self.lbl_saldo_anspruch.setText(f"{sal.get('anspruch', 0):g}")
            self.lbl_saldo_genommen.setText(f"{sal.get('genommen', 0):g}")
            self.lbl_saldo_rest.setText(f"{sal.get('rest', 0):g}")
            self.lbl_saldo_rest.setStyleSheet(
                f"color:{ROT}; font-size:18px; font-weight:600;"
                "background:transparent;"
                if sal.get("rest", 0) < 0 else
                "font-size:18px; font-weight:600; background:transparent;")
        except AttributeError:
            pass
        self._portal_saldo_rest = sal.get("rest", 0)
        self._portal_werktage_update()
        # Dashboard-Kurzkennzahlen; durch den Login strikt auf die
        # eigene Personalnummer begrenzt.
        if hasattr(self, "portal_kpi_urlaub"):
            self.portal_kpi_urlaub.setText(
                f"{sal.get('rest', 0):g}" if m else "—")
            antraege_offen = sum(
                1 for a in _daten.load_antraege()
                if m and str(a.get('persnr')) == str(m.get('persnr'))
                and str(a.get('status') or '').lower() in ('beantragt', 'offen'))
            self.portal_kpi_antraege.setText(str(antraege_offen) if m else "—")
            kw_heute = heute.isocalendar()
            schichten_woche = sum(
                1 for z in _daten.load_schichten()
                if m and str(z.get('persnr')) == str(m.get('persnr'))
                and int(z.get('jahr') or 0) == kw_heute.year
                and int(z.get('kw') or 0) == kw_heute.week)
            self.portal_kpi_schicht.setText(str(schichten_woche) if m else "—")
        # Übersichts-Karten mit maximal zwei aktuellen Vorgängen je Art.
        if hasattr(self, "portal_antraege_kurz"):
            antraege = sorted((a for a in _daten.load_antraege()
                               if m and str(a.get("persnr")) == str(m.get("persnr"))),
                              key=lambda a: str(a.get("von", "")), reverse=True)
            wuensche = sorted((w for w in _daten.load_plan_wuensche()
                               if m and str(w.get("persnr")) == str(m.get("persnr"))),
                              key=lambda w: (int(w.get("jahr") or 0),
                                             int(w.get("kw") or 0)), reverse=True)
            antrag_zeilen = [
                f"{a.get('typ') or 'Antrag'} · {a.get('von') or '—'} – {a.get('bis') or '—'} · {a.get('status') or 'offen'}"
                for a in antraege[:2]]
            wunsch_zeilen = [
                f"KW {w.get('kw') or '—'} · {w.get('von') or '—'}–{w.get('bis') or '—'} · {w.get('status') or 'offen'}"
                for w in wuensche[:2]]
            self.portal_antraege_kurz.setText(
                "\n".join(antrag_zeilen) if antrag_zeilen else "Keine Anträge vorhanden")
            self.portal_wuensche_kurz.setText(
                "\n".join(wunsch_zeilen) if wunsch_zeilen else "Keine Wünsche vorhanden")
        self._portal_dashboard_aktualisieren(m, heute, darf_lohn)
        # ---- Anträge (nur eigene, Jahr) ----
        with QSignalBlocker(self.portal_antrag_tree):
            self.portal_antrag_tree.clear()
            if m:
                jahr = str(heute.year)
                for a in _daten.load_antraege():
                    if str(a.get("persnr")) != str(m.get("persnr")):
                        continue
                    if not (str(a.get("von", "")).startswith(jahr)
                            or str(a.get("bis", "")).startswith(jahr)):
                        continue
                    tage = _urlaub.antrag_tage(a)
                    it = QTreeWidgetItem([
                        a.get("typ", ""),
                        f"{a.get('von', '')} – {a.get('bis', '')}",
                        f"{tage:g}", a.get("status", ""), ""])
                    farbe = {"genehmigt": GRUEN, "abgelehnt": ROT,
                             "beantragt": GELB}.get(a.get("status"))
                    if farbe:
                        it.setForeground(3, QColor(farbe))
                    it.setData(0, Qt.UserRole, a.get("id"))
                    self.portal_antrag_tree.addTopLevelItem(it)
                if self.portal_antrag_tree.topLevelItemCount() == 0:
                    self.portal_antrag_tree.addTopLevelItem(
                        QTreeWidgetItem(["Noch keine Anträge",
                                         "Neue Anträge erscheinen hier "
                                         "mit ihrem Status.", "", "", ""]))
        # ---- Dienstplan-Raster (7 Tage, KW-Navigation) ----
        offset = getattr(self, "_portal_plan_offset", 0)
        montag = self._portal_woche_montag(offset)
        iso = montag.isocalendar()
        try:
            kw_txt = f"KW {iso[1]}"
            if offset == 0:
                kw_txt += " (aktuell)"
            self.lbl_portal_kw.setText(kw_txt)
        except AttributeError:
            pass
        schichten_map = {}
        if m:
            for s in _daten.load_schichten():
                if str(s.get("persnr")) != str(m.get("persnr")):
                    continue
                if int(s.get("jahr", 0)) != iso[0] \
                        or int(s.get("kw", 0)) != iso[1]:
                    continue
                schichten_map.setdefault(int(s.get("wochentag", -1)),
                                         []).append(s)
        for i, zelle in enumerate(self._portal_tage):
            d = montag + timedelta(days=i)
            zelle["head"].setText(f"{_W_TAGE[i][:2]} {d.strftime('%d.%m.')}")
            # Nur den Frame stylen; verschachtelte Selektoren im lokalen
            # Stylesheet werden von Qt teils als ungueltig zurueckgewiesen.
            # Die Kinder haben bereits eigene transparente Stylesheets.
            rahmenfarbe = 'palette(link)' if d == heute else 'palette(mid)'
            zelle['frame'].setStyleSheet(
                f'background-color: palette(base); border: 1px solid {rahmenfarbe}; '
                'border-radius: 6px;')
            schichten = schichten_map.get(i, [])
            txt = "\n".join(f"{s.get('von', '')}–{s.get('bis', '')}"
                            for s in schichten) if schichten else "Kein Dienst"
            zelle["schicht"].setText(txt)
            zelle["schicht"].setStyleSheet(
                "color:palette(placeholder-text); font-size:12px; background:transparent;"
                if not schichten else
                "color:palette(link); font-size:12px; background:transparent;"
                "font-weight:600; font-family:'IBM Plex Mono',Consolas,"
                "monospace;")
        # ---- Eigene Wünsche der angezeigten/aller Wochen ----
        self.portal_wunsch_tree.clear()
        if m:
            for w in _daten.load_plan_wuensche():
                if str(w.get("persnr")) != str(m.get("persnr")):
                    continue
                wt = int(w.get("wochentag", 0))
                tag = _W_TAGE[wt] if 0 <= wt < len(_W_TAGE) else str(wt)
                von, bis = w.get("von", ""), w.get("bis", "")
                it = QTreeWidgetItem([
                    f"{w.get('kw', 0)}/{w.get('jahr', 0)}", tag,
                    f"{von}–{bis}" if (von or bis) else "",
                    w.get("notiz", ""), w.get("status", ""),
                    "Zurückziehen" if w.get("status") == _W_BEANTRAGT
                    else ""])
                it.setData(0, Qt.UserRole, w.get("id"))
                farbe = {_W_GENEHMIGT: GRUEN, _W_ABGELEHNT: ROT,
                         _W_BEANTRAGT: GELB}.get(w.get("status"))
                if farbe:
                    it.setForeground(4, QColor(farbe))
                self.portal_wunsch_tree.addTopLevelItem(it)
            if self.portal_wunsch_tree.topLevelItemCount() == 0:
                self.portal_wunsch_tree.addTopLevelItem(QTreeWidgetItem(
                    ["Noch keine Wünsche",
                     "Eingereichte Wunschzeiten siehst du hier.",
                     "", "", "", ""]))
        # ---- Lohnabrechnungen (eigene, freigegeben/abgeschlossen) ----
        # Ohne akt_lohn: Liste leeren (keine Beträge preisgeben).
        self.portal_lohn_tree.clear()
        if m and darf_lohn:
            for l in _daten.load_laeufe():
                if str(l.get("status", "")) not in (
                        _lauf.STATUS_FREIGEGEBEN, _lauf.STATUS_ABGESCHLOSSEN):
                    continue
                for a in l.get("abrechnungen", []):
                    if str(a.get("persnr")) != str(m.get("persnr")):
                        continue
                    it = QTreeWidgetItem([
                        f"{a.get('monat', '')} {l.get('jahr', '')}",
                        f"{a['brutto']:.2f} €", f"{a['netto']:.2f} €",
                        str(l.get("status", "")), "öffnen ↓"])
                    it.setData(0, Qt.UserRole, (l.get("jahr"),
                                                a.get("persnr")))
                    if float(a.get("netto", 0)) < 0:
                        it.setForeground(2, QColor(ROT))
                    self.portal_lohn_tree.addTopLevelItem(it)
            if self.portal_lohn_tree.topLevelItemCount() == 0:
                self.portal_lohn_tree.addTopLevelItem(QTreeWidgetItem(
                    ["Noch keine Abrechnungen vorhanden",
                     "Freigegebene und abgeschlossene Monate erscheinen "
                     "hier.", "", "", ""]))

    def _portal_lohn_pdf(self, item, spalte):
        """Eigene Lohnabrechnung als PDF öffnen (DATEV-Layout).
        Rechte: Ohne 'akt_lohn' (Lohnabrechnung einsehen/erstellen)
        kein Abruf — auch wenn die Gruppe sichtbar bliebe."""
        if not self._darf("akt_lohn"):
            return QMessageBox.information(
                self, "Keine Berechtigung",
                "Für den Abruf von Lohnabrechnungen fehlt Ihnen das "
                "Recht 'Lohnabrechnung einsehen/erstellen'.")
        daten = item.data(0, Qt.UserRole)
        if not daten:
            return
        jahr, persnr = daten
        l = next((x for x in _daten.load_laeufe()
                  if int(x.get("jahr", 0) or 0) == int(jahr)
                  and str(x.get("status", "")) in (
                      _lauf.STATUS_FREIGEGEBEN, _lauf.STATUS_ABGESCHLOSSEN)),
                 None)
        a = next((x for x in (l or {}).get("abrechnungen", [])
                  if str(x.get("persnr")) == str(persnr)), None)
        if not (l and a):
            return
        m = next((x for x in load_mitarbeiter()
                  if x.get("persnr") == persnr), {}) or {}
        try:
            pfad = _dok.datev_abrechnung_pdf(
                dict(a), m, _param.parameter_fuer(int(jahr)), self._firma_fuer_persnr(persnr),
                l)
            self.app._open_file(pfad)
        except Exception as exc:
            QMessageBox.warning(self, "Dokument", f"Fehler: {exc}")
