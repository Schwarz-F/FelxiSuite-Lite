#!/usr/bin/env python3
"""
Reports-Dashboard fuer den Beleg- & Rechnungs-Generator.
Eigenstaendiges Modul – wird von der Hauptdatei als Tab eingebunden.

Layout (wie UI-Prototyp):
- Kopfzeile mit Perioden-Pill-Buttons (Gesamt/Heute/Letzte 7 Tage/...),
  Aktualisieren-Button daneben und PDF-Export rechtsbuendig
- 6 KPI-Karten (Umsatz, Gewinn, Offene Forderungen, Überfällig, Lagerwert,
  Belege) mit farbigem Top-Streifen und grossem, monospaced Wert
- Dashboard-Raster: Balkendiagramm "Umsatz nach Monat", Donut "Umsatz nach
  Belegtyp" mit Legende, Listen-Panel Top-Kunden, Faellige & ueberfaellige
  Rechnungen, Lagerbestaende (niedrigste zuerst) und Kassenumsatz nach
  Zahlungsart

Windows-/macOS-kompatibel.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from collections import defaultdict
from html import escape

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPalette
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QFrame, QFileDialog, QMessageBox, QScrollArea, QSizePolicy,
)

from core import storage as _S
from core.beleg_regeln import belegdatum as _parse_date
from core.beleg_regeln import forderungsstand, ist_aktiver_ausgangsbeleg
from core.doktypen import dokumenttypen_lesesnapshot

ACCENT = "#217346"          # Excel-Gruen (Akzent, wie Prototyp)
GREEN_LIGHT = "#6fbf92"
AMBER = "#d9a441"
RED = "#e05c5c"
BLUE = "#6f9fd8"
GREY = "#8a8a8a"
TEXT_DIM = "#9a9a9a"

PIE_COLORS = {"Rechnungen": ACCENT, "Kassenbons": GREEN_LIGHT,
              "Quittungen": BLUE, "Sonstige": GREY}


def _load_artikel():
    return _S.load_artikelstamm()


def _fmt_eur(v):
    """Deutsches Format, ganze Euro wie im Prototyp: 18.420 EUR"""
    return _fmt_int(round(v))


def _fmt_int(v):
    """Deutsches Tausenderformat: 1.234"""
    return f"{v:,.0f}".replace(",", ".")


_MONATE = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun",
           "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]


def _monats_label(d):
    """Deutscher Monats-Kurzname, unabhaengig vom System-Locale."""
    return _MONATE[d.month - 1]


@dataclass
class _Berichtsdaten:
    umsatz: float
    gewinn: float
    offen: float
    ueberfaellig: float
    lagerwert: float
    beleganzahl: int
    monate: list
    belegtypen: dict
    kunden: list
    faellige: list
    lager: list
    zahlarten: list
    trinkgeld: float


# ---------------------------------------------------------------------------
# Chart-Widgets (ohne externe Abhaengigkeiten)
# ---------------------------------------------------------------------------
class BarChartWidget(QWidget):
    """Einfaches Balkendiagramm."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bars = []          # [(label, value, color)]
        self.setMinimumHeight(200)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_data(self, bars):
        self._bars = bars
        self.update()

    def paintEvent(self, _event):
        if not self._bars:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        bottom = h - 18                      # Platz fuer Achsen-Labels
        vmax = max(v for _l, v, _c in self._bars) or 1
        n = len(self._bars)
        slot = w / n
        bar_w = min(slot * 0.62, 64)
        font = QFont(self.font())
        font.setPointSize(8)
        p.setFont(font)
        for i, (label, value, color) in enumerate(self._bars):
            bh = max(3, (value / vmax) * (bottom - 12))
            x = slot * i + (slot - bar_w) / 2
            p.setPen(Qt.NoPen)
            p.setBrush(self.palette().color(QPalette.ColorRole.Link)
                       if color == ACCENT else QColor(color))
            p.drawRoundedRect(QRectF(x, bottom - bh, bar_w, bh), 3, 3)
            p.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
            p.drawText(QRectF(slot * i, bottom + 2, slot, 14),
                       Qt.AlignHCenter | Qt.AlignTop, label)
        p.end()


class DonutWidget(QWidget):
    """Donut/Pie-Chart."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._slices = []        # [(label, value, color)]
        self.setFixedSize(190, 190)

    def set_data(self, slices):
        self._slices = slices
        self.update()

    def paintEvent(self, _event):
        if not self._slices:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        total = sum(v for _l, v, _c in self._slices) or 1
        rect = QRectF(6, 6, self.width() - 12, self.height() - 12)
        start = 90 * 16                      # bei 12 Uhr beginnen
        for _label, value, color in self._slices:
            span = int(360 * 16 * value / total)
            p.setPen(Qt.NoPen)
            p.setBrush(self.palette().color(QPalette.ColorRole.Link)
                       if color == ACCENT else QColor(color))
            p.drawPie(rect, start, -span)
            start -= span
        p.end()  # volle Pie-Flaeche (wie Prototyp, ohne Donut-Loch)


class ReportsTab(QWidget):
    PERIODEN = ["Gesamt", "Heute", "Letzte 7 Tage", "Dieser Monat",
                "Dieses Jahr"]

    def __init__(self, app, *, initial_refresh=True):
        super().__init__()
        self.app = app
        self._pill_buttons = {}
        self._sichtbare_daten = None
        self._build_ui()
        # Reports-Daten erst laden, sobald dieser Tab benutzt wird.
        # Das explizite refresh() und eigenständige Instanzen bleiben gleich.
        if initial_refresh:
            self.refresh()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 14)
        outer.setSpacing(14)

        # ---- Kopfzeile: Pills links, PDF rechts (immer sichtbar) --------
        head = QHBoxLayout()
        pills = QHBoxLayout()
        pills.setSpacing(8)
        for name in self.PERIODEN:
            b = QPushButton(name)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(self._on_pill)
            b.setProperty("pill", True)
            pills.addWidget(b)
            self._pill_buttons[name] = b
        self._pill_buttons["Letzte 7 Tage"].setChecked(True)
        b_ref = QPushButton("↻ Aktualisieren")
        b_ref.setProperty("class", "ghost")
        b_ref.setCursor(Qt.PointingHandCursor)
        b_ref.clicked.connect(self.refresh)
        pills.addSpacing(10)
        pills.addWidget(b_ref)
        pills.addStretch()
        head.addLayout(pills)
        b_pdf = QPushButton("Report als PDF exportieren")
        b_pdf.setProperty("class", "secondary")
        b_pdf.setCursor(Qt.PointingHandCursor)
        b_pdf.clicked.connect(self.export_pdf)
        head.addWidget(b_pdf)
        outer.addLayout(head)

        # ---- KPI-Karten (immer sichtbar, umbrechend) --------------------
        self.cards_grid = QGridLayout()
        self.cards_grid.setSpacing(10)
        self.card_umsatz = self._card("Umsatz", ACCENT)
        self.card_gewinn = self._card("Gewinn (ca.)", GREEN_LIGHT)
        self.card_offen = self._card("Offene Forderungen", AMBER)
        self.card_faellig = self._card("Überfällig", RED)
        self.card_lager = self._card("Lagerwert (EK)", BLUE)
        self.card_belege = self._card("Belege im Zeitraum", GREY)
        self._card_frames = [c["frame"] for c in
                             (self.card_umsatz, self.card_gewinn,
                              self.card_offen, self.card_faellig,
                              self.card_lager, self.card_belege)]
        outer.addLayout(self.cards_grid)

        # ---- Dashboard-Raster: NUR dieser Bereich scrollt ---------------
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(14)

        # Zeile 1: Balkendiagramm + Donut
        self.chart_monat = BarChartWidget()
        box_monat = self._panel("Umsatz nach Monat")
        box_monat.layout().addWidget(self.chart_monat, 1)

        self.donut_typ = DonutWidget()
        self.lbl_legende = QLabel("")
        self.lbl_legende.setStyleSheet(
            "color: palette(text); font-size: 12px; background: transparent;")
        self.lbl_legende.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.lbl_legende.setTextFormat(Qt.RichText)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.donut_typ, 0, Qt.AlignVCenter)
        row.addWidget(self.lbl_legende, 1)
        box_typ = self._panel("Umsatz nach Belegtyp")
        box_typ.layout().addLayout(row, 1)

        # Zeile 2: Top-Kunden + Faellige
        self.lbl_top = self._list_label()
        box_top = self._panel("Top-Kunden")
        box_top.layout().addWidget(self.lbl_top)

        self.lbl_faellig = self._list_label()
        box_faellig = self._panel("Fällige & überfällige Rechnungen")
        box_faellig.layout().addWidget(self.lbl_faellig)

        # Zeile 3: Lager + Zahlungsarten
        self.lbl_lager = self._list_label()
        box_lager = self._panel("Lagerbestände (niedrigste zuerst)")
        box_lager.layout().addWidget(self.lbl_lager)

        self.lbl_zahlarten = self._list_label()
        box_za = self._panel("Kassenumsatz nach Zahlungsart")
        box_za.layout().addWidget(self.lbl_zahlarten)

        self._panel_frames = [box_monat, box_typ, box_top,
                              box_faellig, box_lager, box_za]
        grid_host = QWidget()
        grid_host.setObjectName("reportGlasInhalt")
        grid_host.setLayout(self.grid)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        scroll.setWidget(grid_host)
        outer.addWidget(scroll, 1)
        self._relayout()

    # ------------------------------------------------------------ Helpers
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()

    def _relayout(self):
        """Responsive Umbrechen: KPI-Karten 6/3/2/1 pro Zeile, Panels
        2- oder 1-spaltig – je nach verfügbarer Breite (wie Web-Grid)."""
        if not hasattr(self, "cards_grid"):
            return
        breite = max(300, self.width() - 28)   # abzügl. Seitenränder
        # KPI-Karten: 6 nebeneinander ab ~1180px, sonst 3x2, 2x3, 1x6
        if breite >= 1180:
            spalten_k = 6
        elif breite >= 640:
            spalten_k = 3
        elif breite >= 430:
            spalten_k = 2
        else:
            spalten_k = 1
        g = self.cards_grid
        for i, w in enumerate(self._card_frames):
            g.addWidget(w, i // spalten_k, i % spalten_k)
        for c in range(spalten_k):
            g.setColumnStretch(c, 1)
        for c in range(spalten_k, 6):
            g.setColumnStretch(c, 0)

        # Panels: 2-spaltig ab ~860px, sonst untereinander
        spalten_p = 2 if breite >= 860 else 1
        g2 = self.grid
        for i, w in enumerate(self._panel_frames):
            g2.addWidget(w, i // spalten_p, i % spalten_p)
        for c in range(spalten_p):
            g2.setColumnStretch(c, 1)
        for c in range(spalten_p, 2):
            g2.setColumnStretch(c, 0)
        # Zeilenhoehen: Chart-Zeile hoeher, Listenzeilen flexibel
        zeilen = (len(self._card_frames) + spalten_k - 1) // spalten_k
        for r in range(zeilen):
            g.setRowStretch(r, 0)
            g.setRowMinimumHeight(r, 0)
        for r in range(g2.rowCount()):
            g2.setRowStretch(r, 1 if spalten_p == 2 and r == 0 else 1)

    def _panel(self, titel):
        frame = QFrame()
        frame.setObjectName("dashPanel")
        frame.setStyleSheet(
            "QFrame#dashPanel { border: 1px solid palette(mid);"
            " border-radius: 8px; }")
        v = QVBoxLayout(frame)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(8)
        t = QLabel(titel)
        t.setStyleSheet("color: palette(window-text); font-weight: 600; font-size: 13px;"
                        " border: none; background: transparent;")
        v.addWidget(t)
        return frame

    def _list_label(self):
        lbl = QLabel("")
        lbl.setTextFormat(Qt.RichText)
        lbl.setWordWrap(True)
        lbl.setStyleSheet("background: transparent;")
        lbl.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lbl.setMinimumHeight(96)
        return lbl

    def _card(self, titel, farbe):
        """KPI-Karte wie im Prototyp: Label oben, Mono-Wert darunter."""
        frame = QFrame()
        frame.setObjectName("reportKpiCard")
        if farbe == ACCENT:
            farbe = "palette(link)"
        frame.setStyleSheet(
            f"QFrame#reportKpiCard {{ border: 1px solid palette(mid);"
            f" border-top: 3px solid {farbe}; border-radius: 6px; }}")
        v = QVBoxLayout(frame)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(4)
        t = QLabel(titel)
        t.setStyleSheet("color: palette(placeholder-text); font-size: 10px; border: none;"
                        " background: transparent;")
        val = QLabel("–")
        f = QFont("Consolas")
        f.setPointSize(15)
        f.setBold(True)
        val.setFont(f)
        val.setStyleSheet("color: palette(text); border: none;"
                          " background: transparent;")
        v.addWidget(t)
        v.addWidget(val)
        return {"frame": frame, "value": val}

    def _on_pill(self):
        sender = self.sender()
        if sender is not None:            # echter Klick -> exklusiv schalten
            clicked = sender.text()
            for name, b in self._pill_buttons.items():
                if name != clicked:
                    b.setChecked(False)
            if not self._pill_buttons[clicked].isChecked():
                self._pill_buttons[clicked].setChecked(True)
        self.refresh()

    def _aktive_periode(self):
        for name, b in self._pill_buttons.items():
            if b.isChecked():
                return name
        return "Gesamt"

    # ------------------------------------------------------------- Daten
    @staticmethod
    def _in_periode(datum, heute, periode):
        if datum is None:
            return True
        if periode == "Heute":
            return datum == heute
        if periode == "Letzte 7 Tage":
            return datum >= heute - timedelta(days=7)
        if periode == "Dieser Monat":
            return datum.year == heute.year and datum.month == heute.month
        if periode == "Dieses Jahr":
            return datum.year == heute.year
        return True

    @staticmethod
    def _typ_gruppe(typ):
        t = (typ or "").lower()
        if "rechnung" in t:
            return "Rechnungen"
        if "bon" in t:
            return "Kassenbons"
        if "quittung" in t:
            return "Quittungen"
        return "Sonstige"

    def _berichtsdaten(self, heute, periode):
        """Berechnet die gemeinsamen Daten für Bildschirm und PDF."""
        records = self.app.belege_records
        stamm = _load_artikel()
        ek_map = {a.get("name", "").lower(): a.get("ek_preis", 0) for a in stamm}
        monatssummen = defaultdict(float)
        belegtypen = defaultdict(float)
        kunden = defaultdict(lambda: [0, 0.0])
        zahlarten = defaultdict(lambda: [0, 0.0])
        umsatz = wareneinsatz = trinkgeld = 0.0
        beleganzahl = 0
        with dokumenttypen_lesesnapshot():
            offen, ueberfaellig, faellige = forderungsstand(records, heute)
            for rec in records:
                if not ist_aktiver_ausgangsbeleg(rec):
                    continue
                datum = _parse_date(rec.get("datum"))
                betrag = rec.get("gesamtbetrag", 0)
                if datum is not None:
                    monatssummen[datum.year, datum.month] += betrag
                if not self._in_periode(datum, heute, periode):
                    continue

                beleganzahl += 1
                umsatz += betrag
                for item in rec.get("items", []):
                    if item.get("preis", 0) > 0:
                        ek_preis = ek_map.get(item.get("name", "").lower(), 0)
                        wareneinsatz += ek_preis * item.get("menge", 0)
                belegtypen[self._typ_gruppe(rec.get("typ", "?"))] += betrag
                name = (rec.get("empfaenger") or {}).get("name") or "(ohne Kunde)"
                kunden[name][0] += 1
                kunden[name][1] += betrag

                kasse = rec.get("kasse")
                if not kasse:
                    continue
                zahlart = str(kasse.get("zahlart", ""))
                kartendaten = kasse.get("kartendaten") or {}
                if zahlart.lower() == "bar":
                    key = "Bar"
                elif zahlart == "Rechnung":
                    key = "Rechnung (Kasse)"
                elif zahlart.startswith("ohne Zahlung"):
                    key = "0-EUR-Bon (100% Rabatt)"
                elif zahlart.startswith("Aufteilen"):
                    key = "Splitzahlung"
                elif kartendaten.get("kartenart"):
                    key = f"Karte – {kartendaten['kartenart']}"
                else:
                    key = f"Karte – {kasse.get('terminal', 'Terminal')}"
                zahlarten[key][0] += 1
                zahlarten[key][1] += betrag
                trinkgeld += kasse.get("trinkgeld") or 0

        monate = []
        jahr, monat = heute.year, heute.month
        for _ in range(7):
            label = _monats_label(datetime(jahr, monat, 1))
            monate.append((label, monatssummen[jahr, monat], ACCENT))
            monat -= 1
            if monat == 0:
                jahr, monat = jahr - 1, 12
        monate.reverse()

        lager = [a for a in stamm if a.get("bestand") is not None]
        lagerwert = sum(a.get("ek_preis", 0) * a["bestand"] for a in lager)
        lager.sort(key=lambda a: a["bestand"])
        return _Berichtsdaten(
            umsatz=umsatz, gewinn=umsatz - wareneinsatz, offen=offen,
            ueberfaellig=ueberfaellig, lagerwert=lagerwert, beleganzahl=beleganzahl,
            monate=monate, belegtypen=belegtypen, faellige=faellige, lager=lager,
            kunden=sorted(kunden.items(), key=lambda eintrag: -eintrag[1][1])[:15],
            zahlarten=sorted(zahlarten.items(), key=lambda eintrag: -eintrag[1][1]),
            trinkgeld=trinkgeld)

    def refresh(self):
        if not hasattr(self, "card_umsatz"):
            return
        daten = self._berichtsdaten(datetime.now().date(), self._aktive_periode())
        self._sichtbare_daten = daten
        self._daten_anzeigen(daten)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and getattr(self, "_sichtbare_daten", None):
            # Bereits berechnete Werte neu zeichnen, ohne das Archiv neu zu laden.
            self._daten_anzeigen(self._sichtbare_daten)

    def _daten_anzeigen(self, daten):
        self.card_umsatz["value"].setText(_fmt_eur(daten.umsatz))
        self.card_gewinn["value"].setText(_fmt_eur(daten.gewinn))
        self.card_offen["value"].setText(_fmt_eur(daten.offen))
        self.card_faellig["value"].setText(_fmt_eur(daten.ueberfaellig))
        self.card_lager["value"].setText(_fmt_eur(daten.lagerwert))
        self.card_belege["value"].setText(_fmt_int(daten.beleganzahl))
        self.chart_monat.set_data(daten.monate)

        total = sum(daten.belegtypen.values())
        slices, legend = [], []
        for name in ("Rechnungen", "Kassenbons", "Quittungen", "Sonstige"):
            betrag = daten.belegtypen.get(name, 0)
            if betrag:
                anteil = (betrag / total * 100) if total else 0
                slices.append((name, betrag, PIE_COLORS[name]))
                farbe = (self.palette().color(QPalette.ColorRole.Link).name()
                         if PIE_COLORS[name] == ACCENT else PIE_COLORS[name])
                legend.append(
                    f"<span style='color:{farbe};font-size:13px;'"
                    f"'>■</span> {name} — {anteil:.0f}%")
        self.donut_typ.set_data(slices)
        self.lbl_legende.setText("<br>".join(legend) if legend else "Keine Belege im Zeitraum")

        self._fill_list(self.lbl_top,
                        [(name, _fmt_eur(wert[1]), "") for name, wert in daten.kunden])

        rows = []
        for rec, _, delta in daten.faellige:
            nummer = rec.get("rechnungsnummer", "")
            kunde = (rec.get("empfaenger") or {}).get("name", "")
            if delta < 0:
                status, farbe = f"seit {-delta} {'Tag' if delta == -1 else 'Tagen'}", RED
            elif delta == 0:
                status, farbe = "heute fällig", AMBER
            else:
                status, farbe = f"fällig in {delta} {'Tag' if delta == 1 else 'Tagen'}", TEXT_DIM
            rows.append((f"{nummer} · {kunde}", status, farbe))
        self._fill_list(self.lbl_faellig, rows)

        rows = []
        for artikel in daten.lager[:8]:
            bestand = artikel["bestand"]
            minimum = artikel.get("min_bestand")
            if bestand <= 0:
                farbe = RED
            elif minimum is not None and bestand < minimum:
                farbe = AMBER
            else:
                farbe = TEXT_DIM
            rows.append((artikel.get("name", ""), f"{_fmt_int(bestand)} Stk.", farbe))
        self._fill_list(self.lbl_lager, rows)

        rows = [(name, _fmt_eur(wert[1]), TEXT_DIM) for name, wert in daten.zahlarten]
        if daten.trinkgeld:
            rows.append(("Trinkgeld (nicht im Umsatz)", _fmt_eur(daten.trinkgeld), TEXT_DIM))
        self._fill_list(self.lbl_zahlarten, rows)

    def _fill_list(self, lbl, rows):
        """Fuellt ein Rich-Text-Label als zweispaltige Liste
        (Text links, Wert rechtsbuendig)."""
        if not rows:
            lbl.setText("Keine Daten")
            return
        gedimmt = self.palette().color(QPalette.ColorRole.PlaceholderText).name()
        html = ["<table width='100%' cellspacing='0' cellpadding='2'>"]
        for row in rows:
            text, wert = (escape(str(wert)) for wert in row[:2])
            farbe = row[2] if len(row) > 2 else None
            if farbe == TEXT_DIM:
                farbe = gedimmt
            farbstil = f"color:{farbe}; " if farbe else ""
            html.append(
                "<tr>"
                f"<td style='padding:4px 0;'>{text}</td>"
                f"<td align='right' style='{farbstil}padding:4px 0;'>"
                f"{wert}</td>"
                "</tr>")
        html.append("</table>")
        lbl.setText("".join(html))

    # -------------------------------------------------------------- PDF
    def export_pdf(self):
        try:
            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.lib.units import mm
            from reportlab.lib import colors
            from reportlab.lib.styles import getSampleStyleSheet
            from reportlab.platypus import (SimpleDocTemplate, Table,
                                            TableStyle, Paragraph, Spacer)
        except ImportError:
            return QMessageBox.critical(self, "Fehler",
                                        "reportlab ist nicht installiert.")
        path, _ = QFileDialog.getSaveFileName(
            self, "Report exportieren",
            f"Report_{datetime.now().strftime('%Y%m%d')}.pdf", "PDF (*.pdf)")
        if not path:
            return
        erstellt = datetime.now()
        periode = self._aktive_periode()
        daten = self._berichtsdaten(erstellt.date(), periode)
        styles = getSampleStyleSheet()
        doc = SimpleDocTemplate(path, pagesize=landscape(A4),
                                leftMargin=14 * mm, rightMargin=14 * mm,
                                topMargin=14 * mm, bottomMargin=14 * mm)
        el = [Paragraph(f"Geschäftsreport – {periode}",
                        styles["Heading1"]),
              Paragraph(erstellt.strftime("Erstellt: %d.%m.%Y %H:%M"),
                        styles["Normal"]), Spacer(1, 4 * mm)]
        kpis = [["Umsatz", _fmt_eur(daten.umsatz)],
                ["Gewinn (ca.)", _fmt_eur(daten.gewinn)],
                ["Offene Forderungen", _fmt_eur(daten.offen)],
                ["Überfällig", _fmt_eur(daten.ueberfaellig)],
                ["Lagerwert (EK)", _fmt_eur(daten.lagerwert)],
                ["Belege", _fmt_int(daten.beleganzahl)]]
        t = Table(kpis, colWidths=[60 * mm, 60 * mm])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.grey),
                               ("FONTSIZE", (0, 0), (-1, -1), 10)]))
        el.append(t)
        el.append(Spacer(1, 6 * mm))

        if daten.monate:
            el.append(Paragraph("Umsatz nach Monat", styles["Heading2"]))
            rows = [["Monat", "Umsatz"]]
            rows += [[label, _fmt_eur(wert)] for label, wert, _ in daten.monate if wert]
            tt = Table(rows, colWidths=[60 * mm, 60 * mm])
            tt.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3d2f")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.grey)]))
            el.append(tt)
            el.append(Spacer(1, 5 * mm))

        def section(title, rows, headers):
            el.append(Paragraph(title, styles["Heading2"]))
            data = [headers] + [[str(c) for c in r] for r in rows]
            tt = Table(data, repeatRows=1)
            tt.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e3d2f")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("GRID", (0, 0), (-1, -1), 0.3, colors.grey)]))
            el.append(tt)
            el.append(Spacer(1, 5 * mm))

        section("Top-Kunden",
                [[n, str(v[0]), _fmt_eur(v[1])]
                 for n, v in daten.kunden],
                ["Kunde", "Belege", "Umsatz"])

        rows = []
        for r, rest, delta in daten.faellige:
            status = (f"seit {-delta} Tagen überfällig" if delta < 0
                      else ("heute fällig" if delta == 0
                            else f"fällig in {delta} Tagen"))
            rows.append([r.get("rechnungsnummer", ""),
                         (r.get("empfaenger") or {}).get("name", ""),
                         r.get("faellig", ""),
                         _fmt_eur(rest),
                         status])
        section("Fällige & überfällige Rechnungen", rows,
                ["Nummer", "Empfänger", "Fällig", "Offen", "Status"])

        section("Lagerbestände (niedrigste zuerst)",
                [[a.get("name", ""), f"{a['bestand']:g}",
                  _fmt_eur(a.get("ek_preis", 0) * a["bestand"])]
                 for a in daten.lager[:20]],
                ["Artikel", "Bestand", "Lagerwert"])

        section("Kassenumsatz nach Zahlungsart",
                [[key, str(v[0]), _fmt_eur(v[1])]
                 for key, v in daten.zahlarten],
                ["Zahlungsart", "Anzahl", "Betrag"])

        # Belegtyp-Verteilung
        total = sum(daten.belegtypen.values())
        if total:
            section("Umsatz nach Belegtyp",
                    [[name, f"{v / total * 100:.0f}%", _fmt_eur(v)]
                     for name, v in sorted(daten.belegtypen.items(), key=lambda x: -x[1])],
                    ["Typ", "Anteil", "Umsatz"])

        doc.build(el)
        QMessageBox.information(self, "Export", f"Report exportiert:\n{path}")
