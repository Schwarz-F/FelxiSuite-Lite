"""Dashboard – Standard-Startscreen nach UI-Prototyp (beleg-rechnung-ui.html).

Zeigt beim Programmstart statt der Aufträge-Liste einen Überblick:
- Begrüßung („Guten Morgen, <Name>") mit Datum und Schnellaktionen
- 4 KPI-Kacheln: Umsatz heute, Offene Forderungen, Überfällig, Kassenstand
- Letzte Dokumente (Klick/Doppelklick öffnet die Vorschau)
- Kassenstatus (GEÖFFNET/GESCHLOSSEN + Bargeld, Button zum Öffnen)
- Fällig & überfällig (überfällige und demnächst fällige Rechnungen)
- Warnungen (Bestände unter Mindestbestand, TSE-Simulation)
- Diese Woche (Belege erstellt, Neue Kunden, Mahnungen versendet)
- Schnellstempel (Kommen/Gehen/Pause für den zugeordneten Mitarbeiter)

Mehrere Dashboards (NEU): Es können beliebige viele Dashboards angelegt
werden (verschiedene Arbeitsplätze), jedes mit eigener Kachel-Auswahl
und Nutzer-Freigaben. Der Wechsler unten am Rand arbeitet wie
Excel-Sheet-Tabs (schmale Leiste + '+'). Die Auswahl je Benutzer und die
Standardkonfiguration persistiert core/dashboards.py.

Alle Daten werden live aus dem Storage berechnet (Belege, Kunden,
Artikelstamm, Kassenstatus, Kassenbuch) – kein Mockup-Datenbestand.

Auto-Refresh: Ein QTimer aktualisiert alle 60 Sekunden, solange der
Tab sichtbar ist (showEvent startet, hideEvent stoppt den Timer).
"""
from datetime import date, datetime, timedelta

from PySide6.QtCore import QByteArray, Qt, QTimer, QEvent, QSize
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFrame,
                               QLabel, QPushButton, QScrollArea, QGridLayout,
                               QSizePolicy, QTabBar, QMenu, QDialog, QBoxLayout, QLayout,
                               QCheckBox, QListWidget, QListWidgetItem,
                               QLineEdit, QMessageBox, QInputDialog,
                               QFormLayout, QTreeWidgetItem, QTableWidget,
                               QHeaderView, QTreeWidget,
                               QAbstractItemView, QTableWidgetItem, QTabWidget)
# Local-only loaders remain patchable for tests and resolve dynamically; a
# server-mode import must not capture a temporarily disabled local loader.
def load_belege(*args, **kwargs):
    from core import storage
    return storage.load_belege(*args, **kwargs)


def load_kunden(*args, **kwargs):
    from core import storage
    return storage.load_kunden(*args, **kwargs)


def load_artikelstamm(*args, **kwargs):
    from core import storage
    return storage.load_artikelstamm(*args, **kwargs)


def load_kasse_state(*args, **kwargs):
    from core import storage
    return storage.load_kasse_state(*args, **kwargs)
from core import dashboards as _dash
from core.beleg_regeln import belegdatum as _parse_date, forderungsstand
from ui.sizing import editable_columns
from tabs.dashboard_widgets import (MIME, DragHandle, UserWidget, WidgetEditor,
                                    valid_widget, KIND_NAMES)
from tabs.dashboard_studio import DashboardStudioDialog

# Farben aus dem Design (app.APP_QSS-Variablen)
ACCENT = "#217346"
ST_PAID = "#4caf7d"
ST_PARTIAL = "#d9a441"
ST_PENDING = "#e05c5c"
ST_DRAFT = "#6f9fd8"
ST_ISSUED = "#6fbf92"
ST_CANCELLED = "#8a8a8a"
TEXT_DIM = "#8a8a8a"
TEXT_FAINT = "#5f5f5f"
BORDER = "#3c3c3c"
PANEL = "#252526"
ROW_HOVER = "#28282a"
MONO = '"IBM Plex Mono", Consolas, monospace'

STATUS_LABELS = {"bezahlt": "Bezahlt", "teilweise": "Teilweise",
                 "ausstehend": "Ausstehend", "storniert": "Storniert",
                 "entwurf": "Entwurf", "abgebrochen": "Abgebrochen",
                 "offen": "Offen", "ausgestellt": "Ausgestellt", "zu bezahlen": "Zu bezahlen",
                 "rueckzahlung_offen": "Rückzahlung offen", "rueckzahlung_teilweise": "Teilweise rückgezahlt",
                 "rueckgezahlt": "Rückgezahlt", "rueckzahlung_pruefen": "Rückzahlung prüfen"}
STATUS_COLORS = {"bezahlt": ST_PAID, "teilweise": ST_PARTIAL,
                 "ausstehend": ST_PENDING, "storniert": ST_CANCELLED,
                 "entwurf": ST_DRAFT, "abgebrochen": ST_PENDING,
                 "offen": ST_PARTIAL, "ausgestellt": ST_ISSUED, "zu bezahlen": ST_PARTIAL,
                 "rueckzahlung_offen": ST_PARTIAL, "rueckzahlung_teilweise": ST_PARTIAL,
                 "rueckgezahlt": ST_PAID, "rueckzahlung_pruefen": ST_PENDING}

TAGESZEIT = [(5, "Guten Morgen"), (11, "Guten Tag"),
             (17, "Guten Abend"), (22, "Guten Abend")]


def _wechsler_aktion(name, tooltip, symbol, *, primary=False):
    """Kompakte Footer-Aktion ohne die Innenabstände normaler Textschaltflächen."""
    button = QPushButton()
    button.setObjectName(name)
    button.setAccessibleName(tooltip)
    button.setToolTip(tooltip)
    button.setFixedSize(26, 23)
    button.setIconSize(QSize(18, 18))
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           '<path fill="none" stroke="#f4f4f4" stroke-width="2.4" '
           f'stroke-linecap="round" stroke-linejoin="round" d="{symbol}"/></svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode("ascii")))
    icon = QIcon()
    for pixels in (18, 23, 27, 36, 54):
        pixmap = QPixmap(pixels, pixels)
        pixmap.fill(Qt.transparent)
        pixmap.setDevicePixelRatio(pixels / 18)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        icon.addPixmap(pixmap)
    button.setIcon(icon)
    button.setProperty("dashboardButton", True)
    button.setProperty("dashboardPrimary", primary)
    return button


def _grenze(wert, standard, minimum, maximum):
    """Ganzzahl in [minimum, maximum] - fehlerhafte oder fehlende
    Angaben fallen auf den Standard zurück (Raster kollabiert nie)."""
    if not isinstance(wert, int) or isinstance(wert, bool):
        return standard
    if maximum < minimum:
        maximum = minimum
    return max(minimum, min(maximum, wert))

REFRESH_MS = 60_000        # Auto-Refresh-Intervall (1 Minute)

# Compatibility for callers that render this tab bar standalone.
WECHSLER_QSS = (
    "QTabBar{background:transparent;border:none;}"
    "QTabBar::tab{background:palette(base);color:palette(text);padding:1px 10px;"
    "margin:0 1px;border:1px solid palette(mid);border-bottom:none;border-radius:4px 4px 0 0;}"
    "QTabBar::tab:selected{border-top:2px solid palette(link);font-weight:600;}"
)


class DashboardNameTabs(QTabBar):
    """Tab-Breite wird durch den vollständigen Namen statt globales QSS bestimmt."""

    def tabSizeHint(self, index):
        base = super().tabSizeHint(index)
        from PySide6.QtGui import QFontMetrics
        name = self.tabText(index).replace('&', '&&')
        needed = QFontMetrics(self.font()).horizontalAdvance(name) + 34
        return QSize(max(base.width(), needed), 23)


def _eur(n):
    """Deutsche Währungsformatierung: 1.842,00 €"""
    try:
        n = float(n)
    except (TypeError, ValueError):
        n = 0.0
    s = f"{n:,.2f}".replace(",", "§").replace(".", ",").replace("§", ".")
    return f"{s} €"


def _umsatz_letzte_sieben_tage(records, heute):
    """Summiere den Ausgangsumsatz in einem Durchlauf über die Belege.

    Beträge und Statusfilter entsprechen dem bisherigen Dashboard-Chart;
    unbekannte oder anders formatierte Datumsangaben werden ignoriert.
    Keine Zwischenspeicherung über Refresh-Grenzen: geänderte Belege sind
    bei der nächsten Aktualisierung unmittelbar sichtbar.
    """
    from core.beleg_regeln import ist_eingang, ist_betragswirksam
    from core.doktypen import dokumenttypen_lesesnapshot

    with dokumenttypen_lesesnapshot():
        beginn = heute - timedelta(days=6)
        summen = {beginn + timedelta(days=i): 0 for i in range(7)}
        for rec in records:
            tag = _parse_date(rec.get('datum', ''))
            if tag not in summen or rec.get('typ') == 'Storno' or rec.get('status') == 'storniert':
                continue
            if not ist_eingang(rec) and ist_betragswirksam(rec):
                summen[tag] += rec.get('gesamtbetrag', 0)
        return list(summen.items())


def _greeting():
    h = datetime.now().hour
    for start, text in TAGESZEIT:
        if h >= start:
            return text
    return "Guten Tag"


def _session_login(app):
    try:
        return getattr(getattr(app, "session", None), "login", "") or ""
    except Exception:
        return ""


class DashboardTab(QWidget):
    """Standard-Startscreen (erster Sidebar-Eintrag)."""

    def __init__(self, app, data_source=None):
        super().__init__()
        self.app = app
        self._server_dashboard_source = data_source
        self._dash_names = []       # aktuelle Namen im Wechsler (Cache)
        self._edit_mode = False
        self._layout_stamp = None
        self._widget_specs = []
        self._custom_widgets = {}
        self._drag_frames = {}
        self._drag_handles = {}
        self._studio = None
        self._header_state = {}
        # Wiederverwendbare Dashboard-Widgets: keine Neuanlage bei jedem Tick.
        self._chart_balken = []
        self._eigene_liste_stand = None
        self._header_keys = ('gruss', 'umsatz', 'offen', 'ueberfaellig',
                             'kosten', 'zu_bezahlen', 'kasse', 'rechnung', 'kunde', 'kasse_button')
        # Eigene Kacheln aus ui_layout.json (Phase 3) - leer, solange
        # der Nutzer keine im Designer angelegt hat. WICHTIG: vor
        # _build_ui()/refresh() initialisiert, sonst greift refresh().
        self._eigene_kacheln = []
        self._overview_page = 0
        self._overview_pages = []
        self._arranging_grid = False
        self._enabled_tiles = set(_dash.STANDARD_KACHELN)
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.timeout.connect(self._arrange_grid)
        self._build_ui()
        self.refresh()
        # Auto-Refresh alle 60 s – läuft nur, solange der Tab sichtbar ist
        # (gestartet in showEvent, gestoppt in hideEvent).
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self._auto_refresh)

    # -------------------------------------------------------- Auto-Refresh
    def _auto_refresh(self):
        """Tick des Timers: nur aktualisieren, wenn der Tab sichtbar ist."""
        if self.isVisible():
            if self._server_dashboard_source is not None:
                request = getattr(self.app, 'request_dashboard_refresh', None)
                if request is not None:
                    request()
            else:
                self.refresh()
        # Stempel-Uhr sekündlich mitführen (billig, kein Rechenwerk)
        try:
            from datetime import datetime as _dt
            self.lbl_stempel_uhr.setText(_dt.now().strftime("%H:%M:%S"))
        except (AttributeError, RuntimeError):
            pass

    def showEvent(self, event):
        super().showEvent(event)
        # Beim Login bzw. Shell-Wechsel kann das erste Paint noch vor dem
        # nächsten Timer erfolgen. Die Kacheln müssen zu diesem Zeitpunkt
        # bereits in der tatsächlichen Viewportgröße gepackt sein.
        self.root.activate()
        self._arrange_grid()
        self._timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()

    # ------------------------------------------------------------ UI-Basis
    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        host = QWidget()
        self.dashboard_host = host
        host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.root = QVBoxLayout(host)
        self.root.setSizeConstraint(QLayout.SetNoConstraint)
        self.root.setContentsMargins(12, 8, 12, 6)
        self.root.setSpacing(8)
        outer.addWidget(host, 1)

        self._build_topbar()
        self._build_stempel()
        self._build_grid()
        self._build_wechsler(outer)

    def _build_topbar(self):
        """EINE Leiste oben: Begrüßung + KPI-Kacheln + Schnellaktionen
        (ersetzt die bisherigen zwei Zeilen – wirkt wie ein Header)."""
        bar = QHBoxLayout()
        self._responsive_header = bar
        bar.setSpacing(14)

        # Begrüßung (links, kompakt)
        self._greet_host = QWidget()
        col = QVBoxLayout(self._greet_host)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        self.lbl_greet = QLabel("")
        self.lbl_greet.setStyleSheet(
            "font-size: 16px; font-weight: 600; color: #ffffff;")
        self.lbl_date = QLabel("")
        self.lbl_date.setStyleSheet(
            f"font-size: 11px; color: {TEXT_DIM};")
        col.addWidget(self.lbl_greet)
        col.addWidget(self.lbl_date)
        bar.addWidget(self._greet_host)
        bar.addStretch(1)

        # KPI-Kacheln (mitte, kompakt in einer Zeile)
        self._kpi_host = QWidget()
        row = QGridLayout(self._kpi_host)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.kpi_umsatz = self._kpi_card(
            "Umsatz heute", ACCENT,
            lambda: self._kpi_geklickt("umsatz"),
            "Heutige Belege in Aufträgen anzeigen")
        self.kpi_offen = self._kpi_card(
            "Offene Forderungen", ST_PARTIAL,
            lambda: self._kpi_geklickt("offen"),
            "Offene Forderungen in Aufträgen anzeigen")
        self.kpi_ueberf = self._kpi_card(
            "Überfällig", ST_PENDING,
            lambda: self._kpi_geklickt("ueberfaellig"),
            "Überfällige Rechnungen in Aufträgen anzeigen")
        self.kpi_kosten = self._kpi_card(
            "Reisekosten heute", ST_PARTIAL,
            lambda: self._kpi_geklickt("kosten"),
            "Betriebliche Reisekosten in Aufträgen öffnen")
        self.kpi_zu_bezahlen = self._kpi_card(
            "Zu bezahlen", ST_PARTIAL,
            lambda: self._kpi_geklickt("zu_bezahlen"),
            "Offene Verbindlichkeiten gegenüber Kreditoren anzeigen")
        self.kpi_kasse = self._kpi_card(
            "Kassenstand", ST_ISSUED,
            lambda: self._kpi_geklickt("kasse"),
            "Kassenverwaltung öffnen")
        for index, card in enumerate((self.kpi_umsatz, self.kpi_offen, self.kpi_ueberf,
                     self.kpi_kosten, self.kpi_zu_bezahlen, self.kpi_kasse)):
            row.addWidget(card["frame"], 0, index)

        # Schnellaktionen (rechts)
        self._action_host = QWidget()
        action_row = QHBoxLayout(self._action_host)
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(9)
        self.b_rechnung = QPushButton("+ Neue Rechnung")
        self.b_rechnung.clicked.connect(self._neue_rechnung)
        action_row.addWidget(self.b_rechnung)

        self.b_kunde = QPushButton("+ Neuer Kunde")
        self.b_kunde.setProperty("class", "secondary")
        self.b_kunde.clicked.connect(self._neuer_kunde)
        action_row.addWidget(self.b_kunde)

        self.b_kasse = QPushButton("Zur Kasse →")
        self.b_kasse.setProperty("class", "ghost")
        self.b_kasse.clicked.connect(self._zur_kasse)
        action_row.addWidget(self.b_kasse)
        bar.addWidget(self._action_host)

        self._header_widgets = {
            'gruss': self._greet_host,
            'umsatz': self.kpi_umsatz['frame'], 'offen': self.kpi_offen['frame'],
            'ueberfaellig': self.kpi_ueberf['frame'], 'kosten': self.kpi_kosten['frame'],
            'zu_bezahlen': self.kpi_zu_bezahlen['frame'],
            'kasse': self.kpi_kasse['frame'],
            'rechnung': self.b_rechnung, 'kunde': self.b_kunde,
            'kasse_button': self.b_kasse,
        }
        self._header_captions = {
            'umsatz': self.kpi_umsatz['frame'].layout().itemAt(0).widget(),
            'offen': self.kpi_offen['frame'].layout().itemAt(0).widget(),
            'ueberfaellig': self.kpi_ueberf['frame'].layout().itemAt(0).widget(),
            'kosten': self.kpi_kosten['frame'].layout().itemAt(0).widget(),
            'zu_bezahlen': self.kpi_zu_bezahlen['frame'].layout().itemAt(0).widget(),
            'kasse': self.kpi_kasse['frame'].layout().itemAt(0).widget(),
        }
        self._header_default_labels = {
            'gruss': '', 'umsatz': 'Umsatz heute', 'offen': 'Offene Forderungen',
            'ueberfaellig': 'Überfällig', 'kosten': 'Reisekosten heute', 'zu_bezahlen': 'Zu bezahlen',
            'kasse': 'Kassenstand', 'rechnung': '+ Neue Rechnung',
            'kunde': '+ Neuer Kunde', 'kasse_button': 'Zur Kasse →',
        }
        self._kpi_row = row
        self._actions_row = action_row
        self._greet_buttons = (self.b_rechnung, self.b_kunde, self.b_kasse)
        self.root.addLayout(bar)
        self.root.addWidget(self._kpi_host)

    def _server_can(self, resource, action="read"):
        session = getattr(self.app, "session", None)
        source = self._server_dashboard_source
        return bool(source is not None and source.authorized and session is not None
                    and not getattr(session, "expired", False)
                    and session.allowed(resource, action))

    def _server_unavailable(self, layout, text="Im Serverbetrieb noch nicht verfügbar."):
        self._clear_layout(layout)
        label = QLabel(text)
        label.setWordWrap(True)
        label.setProperty("themeKpiLabel", True)
        layout.addWidget(label)

    def _refresh_server(self):
        """Original-Widgetbaum mit zentralem Snapshot; niemals lokalen Storage öffnen."""
        source = self._server_dashboard_source
        counts = source.counts() if source.authorized and source.loaded else {}
        absent = ("Im Serverbetrieb noch nicht verfügbar." if source.loaded else
                  "Serverdaten werden geladen." if source.authorized else
                  "Kein freigegebener Unternehmenskontext.")
        # Derselbe Standard und dasselbe responsive Raster wie lokal. Der
        # Layout-/Widget-Designer benötigt noch einen zentralen Speicher.
        if not hasattr(self, '_widget_order'):
            self._widget_order = list(self._builtin_grid)
            self._apply_header_state()
        self._enabled_tiles = set(_dash.STANDARD_KACHELN)
        self.stempel_frame.hide()
        if self.wechsler.count() == 0:
            self.wechsler.blockSignals(True)
            self.wechsler.addTab(_dash.STANDARD_NAME)
            self.wechsler.blockSignals(False)
        self._dash_names = [_dash.STANDARD_NAME]
        unavailable_layout = "Zentrale Dashboard-Konfiguration noch nicht verfügbar."
        for control in (self.b_dash_neu, self.b_dash_edit, self.b_eigene_verwalten):
            control.setEnabled(False)
            control.setToolTip(unavailable_layout)
        self.wechsler.setToolTip(unavailable_layout)
        today = date.today()
        session = getattr(self.app, 'session', None)
        user = getattr(session, 'user', {}) if source.authorized else {}
        name = (user.get('display_name') or user.get('name') or '') if isinstance(user, dict) else ''
        firstname = name.split()[0] if isinstance(name, str) and name.split() else ''
        self.lbl_greet.setTextFormat(Qt.PlainText)
        self.lbl_greet.setText(f"{_greeting()}{', ' + firstname if firstname else ''}")
        tage = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
        monate = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]
        self.lbl_date.setText(f"{tage[today.weekday()]}, {today.day}. {monate[today.month - 1]} {today.year}")
        for card in (self.kpi_umsatz, self.kpi_offen, self.kpi_ueberf,
                     self.kpi_kosten, self.kpi_zu_bezahlen, self.kpi_kasse):
            card['value'].setText('—')
            card['frame'].setToolTip(absent)
            card['frame'].setEnabled(False)
            card['frame'].setCursor(Qt.ArrowCursor)
        for action in (self.b_rechnung, self.b_kasse, self.btn_kasse_oeffnen):
            action.setEnabled(False)
            action.setToolTip(absent)
        invoice_available = getattr(self.app, 'dashboard_invoice_create_available', None)
        cash_available = getattr(self.app, 'dashboard_cash_available', None)
        self.b_rechnung.setEnabled(bool(invoice_available and invoice_available()))
        self.b_rechnung.setToolTip("Neuer unverbindlicher Rechnungsentwurf" if self.b_rechnung.isEnabled() else absent)
        self.b_kasse.setEnabled(bool(cash_available and cash_available()))
        self.b_kasse.setToolTip("Zur ungebuchten Kassenvorbereitung" if self.b_kasse.isEnabled() else absent)
        can_new = getattr(self.app, 'dashboard_customer_create_available', None)
        self.b_kunde.setEnabled(bool(self._server_can('customers', 'write') and can_new and can_new()))
        self.b_kunde.setToolTip("Neuer Kunde" if self.b_kunde.isEnabled() else "Kundenanlage nicht freigegeben.")
        self._docs_all.setEnabled(self._server_can('order-drafts'))
        self._fill_server_docs(source.recent_orders(),absent)
        self.lbl_kasse_status.setText('Nicht verfügbar')
        self.lbl_kasse_status.setStyleSheet(f"color: {TEXT_DIM}; font-weight: 600; font-size: 13px;")
        self.lbl_kasse_sub.setText(absent)
        self._server_unavailable(self.faell_lay, absent)
        warning_absent="Bestandswarnungen konnten nicht verifiziert werden." if source.stock_enabled and source.loaded else absent
        self._fill_server_warnings(source.stock_warnings(),warning_absent)
        self._clear_layout(self.wo_lay)
        customer_week = counts.get('customers_created_7d')
        formatted = format(customer_week, ',d').replace(',', '.') if customer_week is not None else '—'
        self.wo_lay.addWidget(self._row('Belege erstellt', '—'))
        self.wo_lay.addWidget(self._row('Neue Kunden (Serveranlage)', formatted))
        self.wo_lay.addWidget(self._row('Mahnungen versendet', '—'))
        # Nicht angebundenes Diagramm bleibt als originales Panel vorhanden.
        # Keine leeren Nullbalken malen, die fälschlich Umsatzfreiheit behaupten.
        self.lbl_chart_summe.setText('—')
        self._server_unavailable(self.chart_lay, absent)
        # Eigene Liste bleibt eine eigene Liste; weder Firmenbestand noch
        # lokale benutzerdefinierte Inhalte werden als eigener Inhalt ausgegeben.
        self.tv_eigene.clear()
        self.tv_eigene.setHeaderLabels(['Eintrag', 'Notiz', 'Status'])
        self.tv_eigene.addTopLevelItem(QTreeWidgetItem(['Nicht verfügbar', absent, '']))
        self._eigene_filtern()
        def count_tooltip(key, label):
            value = format(counts[key], ',d').replace(',', '.') if key in counts else '—'
            return f"{label}: {value}"
        self.b_kunde.setToolTip(self.b_kunde.toolTip() + '\n' + count_tooltip('customers', 'Kunden gesamt'))
        self._docs_all.setToolTip(count_tooltip('order_drafts', 'Offene Auftragsentwürfe'))
        self._builtin_grid['warnungen'].setToolTip('\n'.join((count_tooltip('products', 'Artikel gesamt'),
                                                            count_tooltip('suppliers', 'Lieferanten gesamt'))))
        self._arrange_grid()

    def _fill_server_warnings(self,snapshot,absent):
        if snapshot is None:
            self._server_unavailable(self.warn_lay,absent)
            return
        self._clear_layout(self.warn_lay)
        from decimal import Decimal
        def quantity(value):
            amount=Decimal(value)
            if amount and amount.adjusted() < -6:return str(amount.normalize())
            return format(amount,'f').rstrip('0').rstrip('.') if '.' in value else value
        for item in snapshot['items']:
            number=quantity(item['on_hand']) or '0'
            row=self._row(item['name'],f"Bestand: {number} Stk.",ST_PENDING)
            row.setProperty('serverStockWarning',True)
            for label in row.findChildren(QLabel):
                label.setTextFormat(Qt.PlainText)
                label.setToolTip('')
            row.setToolTip(f"Mindestbestand: {quantity(item['minimum']) or '0'} Stk.")
            self.warn_lay.addWidget(row)
        if not snapshot['items']:
            self.warn_lay.addWidget(QLabel("Keine Warnungen im erfassten Bestand."))
        elif snapshot['total']>len(snapshot['items']):
            self.warn_lay.addWidget(QLabel(f"Weitere Bestandswarnungen: {snapshot['total']-len(snapshot['items'])}"))
        self.warn_lay.addWidget(QLabel("TSE-Status im Serverbetrieb nicht verfuegbar."))

    def set_server_dashboard_source(self, source):
        if self._server_dashboard_source is None or source is None:
            raise ValueError("Server-Dashboard muss mit einer Server-Datenquelle angelegt werden.")
        if source is not self._server_dashboard_source:
            self._server_dashboard_source.clear()
            self._server_dashboard_source = source
        self.refresh()

    def clear_server_dashboard_view(self):
        if self._server_dashboard_source is not None:
            self._server_dashboard_source.clear()
            self.refresh()

    @staticmethod
    def _kpi_card(label, top_color, on_click=None, tooltip=""):
        frame = QFrame()
        frame.setObjectName("kpiCard")
        frame.setProperty("dashboardKpi", True)
        frame.setProperty("dashboardActionable", bool(on_click))
        if top_color != ACCENT:
            frame.setStyleSheet(f"QFrame#kpiCard {{border-top-color: {top_color};}}")
        v = QVBoxLayout(frame)
        v.setContentsMargins(12, 8, 12, 8)
        v.setSpacing(3)
        lbl = QLabel(label)
        lbl.setProperty("themeKpiLabel", True)
        val = QLabel("–")
        val.setProperty("dashboardKpiValue", True)
        v.addWidget(lbl)
        v.addWidget(val)
        if on_click:
            frame.setCursor(Qt.PointingHandCursor)
            frame.setToolTip(tooltip)
            frame.mouseReleaseEvent = lambda event, cb=on_click: cb()
        return {"frame": frame, "value": val}

    def _kpi_geklickt(self, art):
        """KPI-Kachel angeklickt: in Aufträge (mit passendem Filter) bzw.
        Kassenverwaltung springen."""
        if self._server_dashboard_source is not None:
            return
        if art == "kasse":
            # Kassenverwaltung hat Unterseiten -> per Tab-Titel anspringen
            tabs = self.app.tabs
            for i in range(tabs.count()):
                if tabs.tabText(i) == "Kassenverwaltung":
                    tabs.setCurrentIndex(i)
                    return
            return
        self._zu_auftraegen()
        ueb = self.app.uebersicht_tab
        ueb.e_search.clear()
        if hasattr(ueb, "konto_filter"):
            ueb.konto_filter.setCurrentIndex(0)
        if art == "zu_bezahlen":
            ueb.konto_filter.setCurrentIndex(ueb.konto_filter.findData("eingang"))
            ueb.e_status.setCurrentText("Offen")
        elif art == "offen":
            ueb.e_status.setCurrentText("Offen")
        elif art == "ueberfaellig":
            ueb.e_status.setCurrentText("Überfällig")
        elif art == "kosten":
            ueb.e_status.setCurrentText("Alle")
            ueb.e_search.setText("Reisekostenabrechnung")
        elif art == "umsatz":
            # Heutige Belege: Status zurücksetzen, Suche = heutiges Datum
            ueb.e_status.setCurrentText("Alle")
            ueb.e_search.setText(datetime.now().strftime("%d.%m.%Y"))

    # ------------------------------------------------- Schnellstempel-Kachel
    def _build_stempel(self):
        """Kachel 'Schnellstempel': Kommen/Gehen/Pause für den Mitarbeiter,
        der dem angemeldeten Benutzerkonto zugeordnet ist (Personal →
        Mitarbeiter → Software-Konten). Gleicher Card-Stil wie das
        Mitarbeiter-Portal (Status-Dot, große Uhr, Buttons 96×38)."""
        frame, lay = self._panel()
        t = QLabel("Schnellstempel")
        t.setStyleSheet(
            "font-size: 14px; font-weight: 600; color: #3fb17a;"
            "background: transparent; border: none;")
        lay.addWidget(t)
        row = QHBoxLayout()
        row.setSpacing(16)
        info = QVBoxLayout()
        info.setSpacing(2)
        state_row = QHBoxLayout()
        state_row.setSpacing(8)
        self.lbl_stempel_dot = QLabel("●")
        self.lbl_stempel_dot.setFixedWidth(14)
        self.lbl_stempel_dot.setStyleSheet(
            "color: #8c8c8c; font-size: 13px; background: transparent;"
            "border: none;")
        self.lbl_stempel = QLabel("Nicht eingestempelt")
        self.lbl_stempel.setStyleSheet(
            "color: #dcdcdc; font-size: 13px; font-weight: 600;"
            "background: transparent; border: none;")
        state_row.addWidget(self.lbl_stempel_dot)
        state_row.addWidget(self.lbl_stempel, 1)
        info.addLayout(state_row)
        row.addLayout(info, 1)
        self.lbl_stempel_uhr = QLabel("")
        self.lbl_stempel_uhr.setStyleSheet(
            "font-size: 22px; font-weight: 300; color: #dcdcdc;"
            "font-family: 'IBM Plex Mono', Consolas, monospace;"
            "background: transparent; border: none;")
        row.addWidget(self.lbl_stempel_uhr)
        self.b_stempel_kommen = QPushButton("Kommen")
        self.b_stempel_kommen.setMinimumSize(96, 38)
        self.b_stempel_kommen.clicked.connect(
            lambda: self._stempel("kommen"))
        self.b_stempel_pause = QPushButton("Pause")
        self.b_stempel_pause.setMinimumSize(96, 38)
        self.b_stempel_pause.setProperty("class", "secondary")
        self.b_stempel_pause.clicked.connect(self._stempel_pause)
        self.b_stempel_gehen = QPushButton("Gehen")
        self.b_stempel_gehen.setMinimumSize(96, 38)
        self.b_stempel_gehen.setProperty("class", "danger")
        self.b_stempel_gehen.clicked.connect(lambda: self._stempel("gehen"))
        row.addWidget(self.b_stempel_kommen)
        row.addWidget(self.b_stempel_pause)
        row.addWidget(self.b_stempel_gehen)
        lay.addLayout(row)
        self.stempel_frame = frame
        self.root.addWidget(frame)

    def _stempel(self, art):
        if self._server_dashboard_source is not None:
            return
        per = getattr(self.app, "personal_tab", None)
        if per is None or not hasattr(per, "_stempel_mit_pause"):
            return
        per._stempel_mit_pause(art)
        try:
            per.refresh()
        except Exception:
            pass
        self.refresh()

    def _stempel_pause(self):
        if self._server_dashboard_source is not None:
            return
        per = getattr(self.app, "personal_tab", None)
        if per is None or not hasattr(per, "_portal_pause_toggle"):
            return
        per._portal_pause_toggle()
        try:
            per.refresh()
        except Exception:
            pass
        self.refresh()

    def _build_grid(self):
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)

        # ---- Letzte Dokumente (spannt 2 Spalten) ----
        docs_frame, docs_lay = self._panel()
        head = QHBoxLayout()
        t = QLabel("Letzte Dokumente")
        t.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #ffffff;")
        head.addWidget(t)
        head.addStretch()
        b_all = QPushButton("Alle ansehen →")
        b_all.setProperty("class", "ghost")
        b_all.clicked.connect(self._zu_auftraegen)
        head.addWidget(b_all)
        self._docs_all = b_all
        docs_lay.addLayout(head)
        self.docs_lay = QVBoxLayout()
        self.docs_lay.setSpacing(0)
        docs_lay.addLayout(self.docs_lay)
        grid.addWidget(docs_frame, 0, 0, 1, 2)

        # ---- Kassenstatus ----
        kasse_frame, kasse_lay = self._panel()
        t = QLabel("Kassenstatus")
        t.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #ffffff;")
        kasse_lay.addWidget(t)
        mini = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(2)
        self.lbl_kasse_status = QLabel("")
        self.lbl_kasse_status.setStyleSheet(
            f"color: {ST_PAID}; font-weight: 600; font-size: 13px;")
        self.lbl_kasse_sub = QLabel("")
        self.lbl_kasse_sub.setStyleSheet(f"color: {TEXT_DIM}; font-size: 11.5px;")
        col.addWidget(self.lbl_kasse_status)
        col.addWidget(self.lbl_kasse_sub)
        mini.addLayout(col)
        mini.addStretch()
        self.btn_kasse_oeffnen = QPushButton("Öffnen")
        self.btn_kasse_oeffnen.setProperty("class", "ghost")
        self.btn_kasse_oeffnen.clicked.connect(self._kasse_oeffnen)
        mini.addWidget(self.btn_kasse_oeffnen)
        kasse_lay.addLayout(mini)
        grid.addWidget(kasse_frame, 1, 0)

        # ---- Fällig & überfällig ----
        faell_frame, faell_lay = self._panel()
        t = QLabel("Fällig & überfällig")
        t.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #ffffff;")
        faell_lay.addWidget(t)
        self.faell_lay = self._body(faell_lay)
        grid.addWidget(faell_frame, 1, 1)

        # ---- Warnungen ----
        warn_frame, warn_lay = self._panel()
        t = QLabel("Warnungen")
        t.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #ffffff;")
        warn_lay.addWidget(t)
        self.warn_lay = self._body(warn_lay)
        grid.addWidget(warn_frame, 2, 0)

        # ---- Diese Woche ----
        wo_frame, wo_lay = self._panel()
        t = QLabel("Diese Woche")
        t.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #ffffff;")
        wo_lay.addWidget(t)
        self.wo_lay = self._body(wo_lay)
        grid.addWidget(wo_frame, 2, 1)

        # ---- Umsatz letzte 7 Tage (Balkendiagramm, Prototyp-Stil) ----
        chart_frame, chart_lay = self._panel()
        head = QHBoxLayout()
        t = QLabel("Umsatz letzte 7 Tage")
        t.setStyleSheet("font-size: 12.5px; font-weight: 600; color: #ffffff;")
        head.addWidget(t)
        head.addStretch()
        self.lbl_chart_summe = QLabel("")
        self.lbl_chart_summe.setStyleSheet(
            f"font-family: {MONO}; font-size: 11.5px; color: {TEXT_DIM};")
        head.addWidget(self.lbl_chart_summe)
        chart_lay.addLayout(head)
        self.chart_lay = self._body(chart_lay)
        grid.addWidget(chart_frame, 3, 0, 1, 2)

        # ---- Eigene Liste (Tabelle mit eigenen Einträgen + Filter) ----
        eig_frame, eig_lay = self._panel()
        ehead = QHBoxLayout()
        self.lbl_eigene_titel = QLabel("Eigene Liste")
        self.lbl_eigene_titel.setStyleSheet(
            "font-size: 12.5px; font-weight: 600; color: #ffffff;")
        ehead.addWidget(self.lbl_eigene_titel)
        ehead.addStretch()
        ehead.addWidget(QLabel("Filter:"))
        self.e_eigene_filter = QLineEdit()
        self.e_eigene_filter.setProperty("glasSuchfeld", True)
        self.e_eigene_filter.setPlaceholderText("Einträge filtern …")
        self.e_eigene_filter.setClearButtonEnabled(True)
        self.e_eigene_filter.setMaximumWidth(220)
        self.e_eigene_filter.textChanged.connect(self._eigene_filtern)
        ehead.addWidget(self.e_eigene_filter)
        self.b_eigene_verwalten = QPushButton("Verwalten …")
        self.b_eigene_verwalten.setProperty("class", "secondary")
        self.b_eigene_verwalten.setToolTip(
            "Titel, Spalten und Einträge der eigenen Liste bearbeiten")
        self.b_eigene_verwalten.clicked.connect(self._eigene_verwalten)
        ehead.addWidget(self.b_eigene_verwalten)
        eig_lay.addLayout(ehead)
        self.tv_eigene = QTreeWidget()
        self.tv_eigene.setColumnCount(3)
        self.tv_eigene.setHeaderLabels(["Eintrag", "Notiz", "Status"])
        self.tv_eigene.setRootIsDecorated(False)
        self.tv_eigene.setAlternatingRowColors(True)
        self.tv_eigene.setSelectionBehavior(QAbstractItemView.SelectRows)
        editable_columns(self.tv_eigene)
        eig_lay.addWidget(self.tv_eigene)
        grid.addWidget(eig_frame, 4, 0, 1, 2)

        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self._grid = grid            # Raster für eigene Kacheln (Phase 3)
        self._grid_host = QWidget()
        self._grid_host.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self._grid_host.setLayout(grid)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSizeConstraint(QLayout.SetNoConstraint)
        self._grid_host.installEventFilter(self)
        self.root.addWidget(self._grid_host, 1)

        # Kachel-Registry: Key -> Widget(s), die je Dashboard-Konfig
        # ein-/ausgeblendet werden.
        self._tiles = {
            "schnellaktionen": list(self._greet_buttons),
            "kpis": [self._kpi_host],
            "stempel": [self.stempel_frame],
            "letzte_dokumente": [docs_frame],
            "kassenstatus": [kasse_frame],
            "faellig": [faell_frame],
            "warnungen": [warn_frame],
            "woche": [wo_frame],
            "umsatz_chart": [chart_frame],
            "eigene_liste": [eig_frame],
        }
        # Griffe und Drop-Ziele direkt in den vorhandenen Kacheln.
        # Die Kopfzeilen-KPIs und der Schnellstempel bleiben eigenständige
        # Module oberhalb des Rasters; sie lassen sich ein-/ausblenden.
        self._builtin_grid = {
            "letzte_dokumente": docs_frame, "kassenstatus": kasse_frame,
            "faellig": faell_frame, "warnungen": warn_frame,
            "woche": wo_frame, "umsatz_chart": chart_frame,
            "eigene_liste": eig_frame,
        }
        self._grid_widths = {"letzte_dokumente": 2, "umsatz_chart": 2,
                             "eigene_liste": 2}
        for key, frame in self._builtin_grid.items():
            self._install_drag(key, frame)

    @staticmethod
    def _panel():
        frame = QFrame()
        frame.setObjectName("dashPanel")
        v = QVBoxLayout(frame)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(6)
        v.setAlignment(Qt.AlignTop)
        return frame, v

    @staticmethod
    def _body(panel_lay):
        """Inhalts-Layout unter dem Panel-Titel (Titel bleibt beim
        Refresh erhalten, nur die Zeilen werden neu aufgebaut)."""
        body = QVBoxLayout()
        body.setSpacing(0)
        panel_lay.addLayout(body)
        return body

    # --------------------------------------------- Eigene Kacheln (Layout)
    def eigene_kacheln_anwenden(self, kacheln):
        """Eigene Kacheln aus ui_layout.json ins Raster hängen.

        Idempotent: Ein zweiter Aufruf (Mode-Wechsel, Ribbon-Neubau)
        baut nur dann neu, wenn sich die Liste tatsächlich geändert hat.
        Die Kacheln kommen aus dem Designer, ihre Daten kommen aus den
        eigenen Datenbeständen der Software.

        Geschwindigkeit: Beim Start bleibt es beim Gerüst - gefüllt
        wird erst beim nächsten refresh(), und der läuft erst, wenn das
        Dashboard sichtbar ist (der Start liest die Kachel-Daten nicht).
        """
        if self._server_dashboard_source is not None:
            return
        from tabs.eigene_kacheln import kacheln_bauen
        kacheln = list(kacheln or [])
        if kacheln == [k.kachel for k in self._eigene_kacheln]:
            return
        self._eigene_kacheln_entfernen()
        neu, probleme = kacheln_bauen(self.app, kacheln)
        self._eigene_kacheln = neu

        self._arrange_grid()

        if probleme:
            # Sichtbar machen, nicht stillschlucken (Projektregel).
            text = "Dashboard-Kacheln: " + " ".join(probleme)
            print(text)
            try:
                self.app.statusBar().showMessage(text, 12000)
            except Exception:        # noqa: BLE001 - Meldung nie crashen
                pass
        if self.isVisible():
            self.refresh()           # sofort füllen, wenn schon sichtbar

    def _eigene_kacheln_entfernen(self):
        for k in self._eigene_kacheln:
            self._grid.removeWidget(k)
            k.setVisible(False)
            k.deleteLater()
        self._eigene_kacheln = []

    def _eigene_kacheln_aktualisieren(self, dash):
        """Sichtbarkeit + Inhalt der eigenen Kacheln je Dashboard.

        Regel: Passt ``dashboard`` auf den aktiven Namen (leer = alle
        Dashboards), ist die Kachel sichtbar und wird gefüllt."""
        if not self._eigene_kacheln:
            return
        name = (dash or {}).get("name", "")
        for k in self._eigene_kacheln:
            passend = (not k.dashboard) or (k.dashboard == name)
            # Nur der Packer entscheidet, welche Seite gerade sichtbar ist.
            # Sonst erscheinen aus dem QGridLayout entfernte Kacheln mit
            # ihren alten Geometrien als überlappende freie Kinder.
            if passend:
                k.refresh()

    # ------------------------------------------------- Wechsler (Excel-Tabs)
    def _build_wechsler(self, outer):
        """Eigenständige, ruhige Navigationsleiste UNTER dem Dashboard."""
        bar_host = QFrame()
        bar_host.setObjectName('dashboardWechslerHost')
        h = QHBoxLayout(bar_host)
        h.setContentsMargins(10, 2, 10, 2)
        h.setSpacing(6)
        self.wechsler = DashboardNameTabs()
        self.wechsler.setShape(QTabBar.RoundedSouth)
        self.wechsler.setExpanding(False)
        self.wechsler.setDrawBase(False)
        self.wechsler.setUsesScrollButtons(True)
        self.wechsler.setElideMode(Qt.ElideNone)
        self.wechsler.setFixedHeight(23)
        self.wechsler.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.wechsler.setObjectName("dashboardWechsler")
        self.wechsler.setContextMenuPolicy(Qt.CustomContextMenu)
        self.wechsler.customContextMenuRequested.connect(self._wechsler_menu)
        self.wechsler.currentChanged.connect(self._wechsler_gewechselt)
        h.addWidget(self.wechsler, 1)
        self.overview_prev = _wechsler_aktion(
            'dashboardOverviewPrevious', 'Vorherige Übersicht', 'M15 5 L8 12 L15 19')
        self.overview_next = _wechsler_aktion(
            'dashboardOverviewNext', 'Nächste Übersicht', 'M9 5 L16 12 L9 19')
        self.overview_position = QLabel('')
        for button, delta in ((self.overview_prev, -1), (self.overview_next, 1)):
            button.clicked.connect(lambda _=False, d=delta: self._overview_turn(d))
        h.addWidget(self.overview_prev)
        h.addWidget(self.overview_position)
        h.addWidget(self.overview_next)
        self.b_dash_neu = _wechsler_aktion(
            'dashboardAdd', 'Neues Dashboard erstellen und freigeben',
            'M12 5 V19 M5 12 H19', primary=True)
        self.b_dash_neu.clicked.connect(lambda: self._dash_editor(None))
        h.addWidget(self.b_dash_neu)
        self.b_dash_edit = _wechsler_aktion(
            'dashboardEditPencil', 'Dashboard bearbeiten',
            'M15.5 4.5a2.1 2.1 0 0 1 3 3L9 17l-4 1 1-4Z M13 7l4 4 M13 20h6')
        self.b_dash_edit.setToolTip('Dashboard-Studio öffnen: Widgets, Reports und Kopfbereich')
        self.b_dash_edit.clicked.connect(self._open_studio)
        h.addWidget(self.b_dash_edit)
        outer.addWidget(bar_host)

    # ------------------------------------------ Benutzer-Widgets und Drag
    def _install_drag(self, key, frame):
        if key in self._drag_frames:
            return
        self._drag_frames[key] = frame
        frame.setAcceptDrops(True)
        frame.installEventFilter(self)
        handle = DragHandle(frame, key)
        self._drag_handles[key] = handle
        frame.layout().insertWidget(0, handle)
        handle.setVisible(self._edit_mode)

    def eventFilter(self, watched, event):
        if watched is getattr(self, '_grid_host', None) and event.type() == QEvent.Resize:
            # Resize wird vor dem Paint geliefert. Nicht bis zum nächsten
            # Eventloop mit der Geometrie der vorherigen Bildschirmgröße malen.
            self._arrange_grid()
        if (event.type() == QEvent.LayoutRequest and
                watched in self._drag_frames.values() and
                getattr(self, '_pack_heights', {}).get(watched) != watched.minimumSizeHint().height()):
            self._fit_timer.start(0)
        if self._edit_mode and watched in self._drag_frames.values():
            ty = event.type()
            if ty in (QEvent.DragEnter, QEvent.DragMove):
                if event.mimeData().hasFormat(MIME):
                    event.acceptProposedAction()
                    return True
            if ty == QEvent.Drop and event.mimeData().hasFormat(MIME):
                source = bytes(event.mimeData().data(MIME)).decode('utf-8', 'ignore')
                target = next((k for k, f in self._drag_frames.items()
                               if f is watched), None)
                if source and target and source != target:
                    self._move_widget(source, target)
                    event.acceptProposedAction()
                    return True
        return super().eventFilter(watched, event)

    def _open_studio(self):
        """Separates nicht-modales Fenster – Dashboard bleibt beim Ziehen bedienbar."""
        if self._server_dashboard_source is not None:
            return
        if self._studio is not None and self._studio.isVisible():
            self._studio.raise_()
            self._studio.activateWindow()
            return
        self._edit_toggled(True)
        studio = DashboardStudioDialog(self, self.app)
        self._studio = studio
        studio.finished.connect(lambda _result: self._studio_closed())
        studio.show()

    def _studio_closed(self):
        self._edit_toggled(False)
        self._studio = None

    def _edit_toggled(self, active):
        if getattr(self, '_server_dashboard_source', None) is not None:
            return
        self._edit_mode = active
        for handle in self._drag_handles.values():
            handle.setVisible(active)
        for widget in self._custom_widgets.values():
            widget.set_editing(active)
        button = self.b_dash_edit
        button.setProperty('dashboardActive', active)
        button.style().unpolish(button)
        button.style().polish(button)
        button.update()
        button.setToolTip('Geöffnetes Dashboard-Studio anzeigen' if active
                          else 'Dashboard-Studio öffnen: Widgets, Reports und Kopfbereich')
        self._arrange_grid()

    def _layout_ident(self, dash):
        return (_session_login(self.app), dash.get('name', 'Standard'))

    def _save_widgets(self):
        if self._server_dashboard_source is not None:
            return
        dash = self._aktuelles_dash() or {}
        login, name = self._layout_ident(dash)
        layout = {'order': list(self._widget_order),
                  'widgets': [w for w in self._widget_specs],
                  'spans': dict(self._grid_widths),
                  'header': dict(self._header_state)}
        _dash.widget_layout_speichern(login, name, layout)
        self._layout_stamp = (login, name, repr(layout))

    def _apply_user_layout(self, konf, dash):
        login, name = self._layout_ident(dash)
        layout = _dash.widget_layout_fuer(konf, login, name)
        stamp = (login, name, repr(layout))
        if stamp == self._layout_stamp:
            return
        self._layout_stamp = stamp
        self._header_state = self._valid_header_state(layout.get('header'))
        self._apply_header_state()
        self._widget_specs = []
        for raw in layout.get('widgets', []):
            if len(self._widget_specs) >= 40:
                break
            spec = valid_widget(raw)
            if spec and spec['id'] not in {w['id'] for w in self._widget_specs}:
                self._widget_specs.append(spec)
        for key, widget in list(self._custom_widgets.items()):
            widget.hide()
            self._grid.removeWidget(widget)
            self._drag_frames.pop(key, None)
            self._drag_handles.pop(key, None)
            widget.deleteLater()
        self._custom_widgets.clear()
        for spec in self._widget_specs:
            self._create_custom(spec)
        default_order = list(self._builtin_grid) + [w['id'] for w in self._widget_specs]
        preferred = layout.get('order', [])
        if not isinstance(preferred, list):
            preferred = []
        self._widget_order = list(dict.fromkeys(k for k in preferred if k in default_order))
        self._widget_order.extend(k for k in default_order if k not in self._widget_order)
        self._grid_widths = {'letzte_dokumente': 2, 'umsatz_chart': 2, 'eigene_liste': 2}
        spans = layout.get('spans', {})
        if isinstance(spans, dict):
            self._grid_widths.update({key: value for key, value in spans.items()
                                     if key in default_order and isinstance(value, int)
                                     and 1 <= value <= 3})
        self._arrange_grid()

    def _valid_header_state(self, value):
        if not isinstance(value, dict):
            value = {}
        all_keys = self._header_keys
        hidden = value.get('hidden', [])
        labels = value.get('labels', {})
        incoming = value.get('order', [])
        order = []
        if isinstance(incoming, list):
            for key in incoming:
                if key in all_keys and key not in order:
                    order.append(key)
        order.extend(k for k in all_keys if k not in order)
        return {
            'hidden': [k for k in hidden if k in all_keys] if isinstance(hidden, list) else [],
            'labels': {k: str(v)[:80] for k, v in labels.items()
                       if k in all_keys and isinstance(v, str)} if isinstance(labels, dict) else {},
            'order': order,
        }

    def _apply_header_state(self):
        state = self._valid_header_state(self._header_state)
        self._header_state = state
        hidden = set(state['hidden'])
        for key, item in self._header_widgets.items():
            item.setVisible(key not in hidden)
        for key, item in self._header_captions.items():
            item.setText(state['labels'].get(key) or self._header_default_labels[key])
        for key in ('rechnung', 'kunde', 'kasse_button'):
            self._header_widgets[key].setText(state['labels'].get(key) or
                                               self._header_default_labels[key])
        # Begrüßung und Datum werden beim regulären Refresh aktualisiert.
        rank = state['order']
        for container, members in ((self._kpi_row, ('umsatz', 'offen', 'ueberfaellig',
                                                   'kosten', 'zu_bezahlen', 'kasse')),
                                   (self._actions_row, ('rechnung', 'kunde', 'kasse_button'))):
            for key in members:
                container.removeWidget(self._header_widgets[key])
            position = 0
            for key in rank:
                if key in members:
                    if container is self._kpi_row:
                        columns = 3 if self.width() < 900 else 6
                        container.addWidget(self._header_widgets[key], position // columns, position % columns)
                        position += 1
                    else:
                        container.addWidget(self._header_widgets[key])
        self._kpi_host.setVisible(any(k not in hidden for k in
            ('umsatz', 'offen', 'ueberfaellig', 'kosten', 'zu_bezahlen', 'kasse')))
        self._action_host.setVisible(any(k not in hidden for k in
            ('rechnung', 'kunde', 'kasse_button')))

    def update_header(self, header):
        if self._server_dashboard_source is not None:
            return
        self._header_state = self._valid_header_state(header)
        self._apply_header_state()
        self._save_widgets()
        self.refresh()

    def _create_custom(self, spec):
        widget = UserWidget(spec, self.app, self._widget_edit, self._widget_remove)
        key = spec['id']
        self._custom_widgets[key] = widget
        self._install_drag(key, widget)
        widget.set_editing(self._edit_mode)

    def _arrange_grid(self):
        """Kacheln vor dem nächsten Paint vollständig und atomar packen."""
        if (self._arranging_grid or not hasattr(self, '_builtin_grid')
                or not hasattr(self, '_widget_order')):
            return
        self._arranging_grid = True
        self._fit_timer.stop()
        updates = self._grid_host.updatesEnabled()
        if updates:
            self._grid_host.setUpdatesEnabled(False)
        try:
            self._pack_grid()
            self._grid.activate()
            # activate() darf bei noch nicht gezeigtem Parent false liefern;
            # die Geometrie wird trotzdem passend zum neuen Viewport gesetzt.
            self._grid.setGeometry(self._grid_host.contentsRect())
        finally:
            self._arranging_grid = False
            if updates:
                self._grid_host.setUpdatesEnabled(True)

    def _pack_grid(self):
        frames = {**self._builtin_grid, **self._custom_widgets}
        ordered = [(key, frames[key]) for key in self._widget_order if key in frames
                   and (key not in self._builtin_grid or key in self._enabled_tiles)]
        ordered += [('designer_' + str(i), card) for i, card in enumerate(self._eigene_kacheln)
                    if not card.dashboard or card.dashboard == getattr(self, '_dashboard_name', '')]
        for frame in list(frames.values()) + self._eigene_kacheln:
            frame.hide()
            self._grid.removeWidget(frame)
        for row in range(self._grid.rowCount()):
            self._grid.setRowStretch(row, 0)
            self._grid.setRowMinimumHeight(row, 0)
        width = self._grid_host.width()
        columns = 3 if width >= 1100 else 2 if width >= 760 else 1
        height = max(120, self._grid_host.height())
        rows, current, span_used, row_height = [], [], 0, 0
        for key, frame in ordered:
            span = self._grid_widths.get(key, 1)
            if isinstance(frame, UserWidget):
                span = self._grid_widths.get(key) or frame.spec.get('span', 1)
            elif key.startswith('designer_'):
                span = _grenze(frame.kachel.get('span_x'), 1, 1, columns)
            span = max(1, min(columns, span))
            if current and span_used + span > columns:
                rows.append((current, row_height))
                current, span_used, row_height = [], 0, 0
            current.append((frame, span_used, span))
            span_used += span
            row_height = max(row_height, 80, frame.minimumSizeHint().height(), frame.minimumHeight())
        if current:
            rows.append((current, row_height))
        pages, page, used = [], [], 0
        for row, minimum in rows:
            gap = self._grid.verticalSpacing()
            if page and used + minimum + gap > height:
                pages.append(page)
                page, used = [], 0
            page.append(row)
            used += minimum + gap
        if page:
            pages.append(page)
        self._overview_pages = pages or [[]]
        self._overview_page = min(self._overview_page, len(self._overview_pages) - 1)
        for r, row in enumerate(self._overview_pages[self._overview_page]):
            self._grid.setRowStretch(r, 1)
            self._grid.setRowMinimumHeight(r, max(frame.minimumSizeHint().height()
                                                  for frame, _, _ in row))
            for frame, column, span in row:
                frame.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
                self._grid.addWidget(frame, r, column, 1, span)
                frame.show()
                frame.layout().activate()
                natural = frame.minimumSizeHint().height()
                if frame.minimumHeight() != natural:
                    frame.setMinimumHeight(natural)
        for column in range(3):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)
        if hasattr(self, 'overview_prev'):
            multiple = len(self._overview_pages) > 1
            for control in (self.overview_prev, self.overview_position, self.overview_next):
                control.setVisible(multiple)
            self.overview_position.setText(f'Übersicht {self._overview_page + 1}/{len(self._overview_pages)}')
            self.overview_prev.setEnabled(self._overview_page > 0)
            self.overview_next.setEnabled(self._overview_page + 1 < len(self._overview_pages))
        self._grid.invalidate()
        self._pack_heights = {frame: frame.minimumSizeHint().height()
                             for frame in frames.values()}

    def _overview_turn(self, delta):
        self._overview_page = max(0, min(len(self._overview_pages) - 1, self._overview_page + delta))
        self._arrange_grid()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, '_responsive_header'):
            return
        self._responsive_header.setDirection(QBoxLayout.LeftToRight)
        self._apply_header_state()
        self._arrange_grid()

    def _move_widget(self, source, target):
        if self._server_dashboard_source is not None:
            return
        order = self._widget_order
        if source not in order or target not in order or source == target:
            return
        order.remove(source)
        order.insert(order.index(target), source)
        self._arrange_grid()
        self._save_widgets()

    def _widget_add(self):
        if self._server_dashboard_source is not None:
            return
        if len(self._widget_specs) >= 40:
            QMessageBox.information(self, 'Dashboard', 'Maximal 40 eigene Widgets je Dashboard.')
            return
        dlg = WidgetEditor(self, self.app)
        if dlg.exec() != QDialog.Accepted or not dlg.ergebnis:
            return
        spec = dlg.ergebnis
        self._widget_specs.append(spec)
        self._widget_order.append(spec['id'])
        self._create_custom(spec)
        self._arrange_grid()
        # Neu hinzugefügte Karte auf ihrer gepackten Seite anzeigen, niemals
        # als frei sichtbares Widget außerhalb des aktiven Gitters.
        frame = self._custom_widgets[spec['id']]
        page = next((i for i, rows in enumerate(self._overview_pages)
                     if any(f is frame for row in rows for f, _, _ in row)), None)
        if page is not None:
            self._overview_page = page
            self._arrange_grid()
        self._save_widgets()

    def _widget_edit(self, key):
        if self._server_dashboard_source is not None:
            return
        old = next((x for x in self._widget_specs if x['id'] == key), None)
        if old is None:
            return
        dlg = WidgetEditor(self, self.app, old)
        if dlg.exec() != QDialog.Accepted or not dlg.ergebnis:
            return
        self._widget_specs[self._widget_specs.index(old)] = dlg.ergebnis
        self._custom_widgets[key].spec = dlg.ergebnis
        self._custom_widgets[key].refresh()
        self._arrange_grid()
        self._save_widgets()

    def _widget_remove(self, key):
        if self._server_dashboard_source is not None:
            return
        self._widget_specs = [w for w in self._widget_specs if w['id'] != key]
        if key in self._widget_order:
            self._widget_order.remove(key)
        widget = self._custom_widgets.pop(key, None)
        if widget:
            widget.hide()
            self._grid.removeWidget(widget)
            self._drag_frames.pop(key, None)
            self._drag_handles.pop(key, None)
            widget.deleteLater()
        self._arrange_grid()
        self._save_widgets()

    # ------------------------------------------------------- Dashboards
    def _aktuelles_dash(self):
        konf = _dash.load_konfig()
        return _dash.aktives_dashboard(konf, _session_login(self.app))

    def _wechsler_sync(self, konf, login):
        """Tab-Leiste auf die sichtbaren Dashboards bringen (Namen-
        Cache verhindert Flackern beim 60-s-Refresh)."""
        liste = _dash.dashboards_fuer(konf, login)
        namen = [d["name"] for d in liste]
        if namen != self._dash_names:
            self._dash_names = namen
            cur_name = (_dash.aktives_dashboard(konf, login) or {}).get("name")
            self.wechsler.blockSignals(True)
            while self.wechsler.count():
                self.wechsler.removeTab(0)
            for n in namen:
                self.wechsler.addTab(n)
            idx = namen.index(cur_name) if cur_name in namen else 0
            if self.wechsler.count():
                self.wechsler.setCurrentIndex(idx)
            self.wechsler.blockSignals(False)
        return liste

    def _wechsler_gewechselt(self, idx):
        if self._server_dashboard_source is not None:
            return
        name = self.wechsler.tabText(idx) if idx >= 0 else ""
        if not name:
            return
        _dash.dashboard_setzen(_session_login(self.app), name)
        self.refresh()

    def _wechsler_menu(self, pos):
        """Kontextmenü des Wechslers: umbenennen, Standard, löschen,
        Kacheln anpassen."""
        if self._server_dashboard_source is not None:
            return
        idx = self.wechsler.tabAt(pos)
        if idx < 0:
            return
        name = self.wechsler.tabText(idx)
        menu = QMenu(self)
        menu.addAction("Kacheln anpassen…",
                       lambda: self._dash_editor(name))
        menu.addAction("Umbenennen…", lambda: self._dash_umbenennen(name))
        menu.addAction("Als Standard für neue Nutzer setzen",
                       lambda: self._dash_standard_setzen(name))
        menu.addSeparator()
        menu.addAction("Löschen…", lambda: self._dash_loeschen(name))
        menu.exec(self.wechsler.mapToGlobal(pos))

    def _dash_umbenennen(self, name):
        if self._server_dashboard_source is not None:
            return
        neu, ok = QInputDialog.getText(self, "Dashboard umbenennen",
                                       "Neuer Name:", text=name)
        neu = (neu or "").strip()
        if not ok or not neu or neu == name:
            return
        konf = _dash.load_konfig()
        if any(d["name"] == neu for d in konf["dashboards"]):
            return QMessageBox.information(self, "Dashboard",
                                           "Name bereits vergeben.")
        for d in konf["dashboards"]:
            if d["name"] == name:
                d["name"] = neu
        if konf.get("standard") == name:
            konf["standard"] = neu
        _dash.widget_layout_umbenennen(konf, name, neu)
        _dash.save_konfig(konf)
        self.refresh()

    def _dash_standard_setzen(self, name):
        if self._server_dashboard_source is not None:
            return
        konf = _dash.load_konfig()
        konf["standard"] = name
        _dash.save_konfig(konf)
        self.refresh()

    def _dash_loeschen(self, name):
        if self._server_dashboard_source is not None:
            return
        if len(self._dash_names) <= 1:
            return QMessageBox.information(
                self, "Dashboard",
                "Das letzte Dashboard kann nicht gelöscht werden.")
        if QMessageBox.question(self, "Dashboard",
                                f"Dashboard '{name}' wirklich löschen?") \
                != QMessageBox.Yes:
            return
        konf = _dash.load_konfig()
        konf["dashboards"] = [d for d in konf["dashboards"]
                              if d["name"] != name]
        if konf.get("standard") == name:
            konf["standard"] = (konf["dashboards"] or [{}])[0].get("name", "")
        _dash.widget_layout_entfernen(konf, name)
        _dash.save_konfig(konf)
        self.refresh()

    def _dash_editor(self, name):
        """Editor: neues Dashboard anlegen (name=None) oder bestehendes
        bearbeiten — Kacheln auswählen, Nutzern freigeben."""
        if self._server_dashboard_source is not None:
            return
        dlg = DashboardEditorDialog(self, name)
        if dlg.exec() == QDialog.Accepted and dlg.ergebnis:
            konf = _dash.load_konfig()
            liste = konf["dashboards"]
            alt = next((d for d in liste if d["name"] == dlg.original_name),
                       None)
            if alt is not None:
                if dlg.original_name != dlg.ergebnis['name']:
                    _dash.widget_layout_umbenennen(
                        konf, dlg.original_name, dlg.ergebnis['name'])
                alt.update(dlg.ergebnis)
            else:
                liste.append(dlg.ergebnis)
            _dash.save_konfig(konf)
            if dlg.ergebnis["name"]:
                _dash.dashboard_setzen(_session_login(self.app),
                                       dlg.ergebnis["name"])
            self.refresh()

    # ------------------------------------------------------- Zeilen-Helper
    def _clear_layout(self, lay):
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.deleteLater()

    def _row(self, left_text, right_text, right_color=TEXT_DIM):
        """Eine rp-row: Links Text, rechts Mono-Wert (farbig möglich)."""
        row = QFrame()
        row.setStyleSheet(
            f"QFrame {{ border-bottom: 1px solid #2c2c2d; background: transparent; }}"
            f"QFrame:hover {{ background: {ROW_HOVER}; }}")
        h = QHBoxLayout(row)
        h.setContentsMargins(2, 6, 2, 6)
        l = QLabel(left_text)
        l.setWordWrap(True)
        l.setMinimumWidth(0)
        l.setToolTip(left_text)
        l.setStyleSheet("font-size: 12.5px; border: none; background: transparent;")
        h.addWidget(l, 1)
        r = QLabel(right_text)
        r.setStyleSheet(
            f"font-family: {MONO}; font-size: 12px; color: {right_color};"
            "border: none; background: transparent;")
        h.addWidget(r)
        return row

    # ------------------------------------------------------------- Refresh
    def refresh(self):
        """Dashboard-Daten konsistent und ohne wiederholte Registry-I/O lesen."""
        if self._server_dashboard_source is not None:
            return self._refresh_server()
        from core.doktypen import dokumenttypen_lesesnapshot
        with dokumenttypen_lesesnapshot():
            return self._refresh_intern()

    def _refresh_intern(self):
        """Alle Kacheln neu berechnen (bei Tab-Wechsel aufgerufen)."""
        if self._server_dashboard_source is not None:
            return self._refresh_server()
        records = list(self.app.belege_records) if hasattr(
            self.app, "belege_records") else load_belege()
        from core.reisekosten_buchung import normalisiere_finanzbeleg
        for record in records:
            normalisiere_finanzbeleg(record)
        heute = datetime.now().date()
        login = _session_login(self.app)

        # ---- Dashboard-Konfig: Wechsler + Kachel-Sichtbarkeit ----
        konf = _dash.load_konfig()
        self._wechsler_sync(konf, login)
        aktiv = dash = _dash.aktives_dashboard(konf, login) or {}
        erlaubt = set(dash.get("kacheln") or _dash.STANDARD_KACHELN)
        self._enabled_tiles = erlaubt
        self._dashboard_name = dash.get("name", "")
        self._apply_user_layout(konf, dash)
        hidden_header = set(self._header_state.get('hidden', []))
        for key, widgets in self._tiles.items():
            if key in self._builtin_grid:
                # Ein Widget, das gerade auf einer anderen Overview-Seite
                # liegt, bleibt verborgen. Nur _pack_grid zeigt Karten.
                continue
            sichtbar = key in erlaubt
            for w in widgets:
                if key == 'schnellaktionen':
                    header_key = next((k for k, item in self._header_widgets.items()
                                       if item is w), '')
                    w.setVisible(sichtbar and header_key not in hidden_header)
                elif key == 'kpis':
                    w.setVisible(sichtbar and any(k not in hidden_header for k in
                        ('umsatz', 'offen', 'ueberfaellig', 'kosten', 'zu_bezahlen', 'kasse')))
                else:
                    w.setVisible(sichtbar)

        # ---- Eigene Liste (Custom-Tabelle mit Einträgen + Filter) ----
        self._eigene_liste_laden()

        # ---- Begrüßung ----
        name = ""
        if getattr(self.app, "session", None):
            name = getattr(self.app.session, "name", "") or ""
        vorname = name.split()[0] if name.split() else ""
        greeting = self._header_state.get('labels', {}).get('gruss', '').strip()
        if greeting:
            greeting = greeting.replace('{name}', vorname).replace('{datum}', heute.strftime('%d.%m.%Y'))
        self.lbl_greet.setText(greeting or f"{_greeting()}{', ' + vorname if vorname else ''}")
        tage = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag",
                "Samstag", "Sonntag"]
        monate = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
                  "August", "September", "Oktober", "November", "Dezember"]
        self.lbl_date.setText(
            f"{tage[heute.weekday()]}, {heute.day}. "
            f"{monate[heute.month - 1]} {heute.year}")

        aktive_recs = [r for r in records
                       if r.get("typ") != "Storno" and r.get("status") != "storniert"
                       and not r.get("entwurf")]

        # Umsätze sind Forderungen, Reisekosten hingegen Ausgaben.
        from core.beleg_regeln import ist_eingang as ist_betriebsausgabe, ist_betragswirksam
        umsatz = sum(r.get("gesamtbetrag", 0) for r in aktive_recs
                     if _parse_date(r.get("datum", "")) == heute
                     and not ist_betriebsausgabe(r) and ist_betragswirksam(r))
        kosten = sum(r.get("gesamtbetrag", 0) for r in aktive_recs
                     if _parse_date(r.get("datum", "")) == heute
                     and ist_betriebsausgabe(r) and ist_betragswirksam(r))
        self.kpi_umsatz["value"].setText(_eur(umsatz))
        self.kpi_kosten["value"].setText(_eur(kosten))
        verbindlichkeiten = sum(max(0, r.get("gesamtbetrag", 0) - r.get("bezahlter_betrag", 0))
            for r in aktive_recs if ist_betriebsausgabe(r) and (ist_betragswirksam(r) or r.get("rueckzahlung_fuer_id"))
            and r.get("status") in ("zu bezahlen", "ausstehend", "teilweise", "ausgestellt", "offen"))
        from core.beleg_regeln import rueckzahlungsstaende
        rueck = rueckzahlungsstaende(aktive_recs)
        verbindlichkeiten += sum(float(stand[1]) for stand in rueck.values()
                                  if stand[0] != "rueckzahlung_pruefen" and stand[2] is None)
        self.kpi_zu_bezahlen["value"].setText(_eur(verbindlichkeiten))

        # ---- KPI: Offene Forderungen / Überfällig ----
        offen, ueberf_sum, faellige = forderungsstand(aktive_recs, heute)
        self.kpi_offen["value"].setText(_eur(offen))
        self.kpi_ueberf["value"].setText(_eur(ueberf_sum))

        # ---- KPI: Kassenstand ----
        state = load_kasse_state()
        self.kpi_kasse["value"].setText(_eur(state.get("bargeld", 0.0)))

        # ---- Letzte Dokumente (max. 6, neueste zuerst) ----
        self._fill_docs(records)

        # ---- Kassenstatus ----
        if state.get("offen"):
            self.lbl_kasse_status.setText("● GEÖFFNET")
            self.lbl_kasse_status.setStyleSheet(
                f"color: {ST_PAID}; font-weight: 600; font-size: 13px;")
            seit = state.get("geoeffnet_am") or ""
            self.lbl_kasse_sub.setText(
                f"seit {seit} · Bargeld {_eur(state.get('bargeld', 0))}")
            self.btn_kasse_oeffnen.setVisible(False)
        else:
            self.lbl_kasse_status.setText("● GESCHLOSSEN")
            self.lbl_kasse_status.setStyleSheet(
                f"color: {ST_PENDING}; font-weight: 600; font-size: 13px;")
            self.lbl_kasse_sub.setText("Kasse ist derzeit nicht geöffnet")
            self.btn_kasse_oeffnen.setVisible(True)

        # ---- Fällig & überfällig ----
        self._fill_faellig(faellige)

        # ---- Warnungen ----
        self._fill_warnungen()

        # ---- Diese Woche ----
        self._fill_woche(records, heute)

        # ---- Umsatz letzte 7 Tage (Balkendiagramm) ----
        self._fill_chart(records, heute)

        # ---- Schnellstempel ----
        self._fill_stempel(dash)

        # ---- Eigene Kacheln aus dem UI-Layout (Designer) ----
        self._eigene_kacheln_aktualisieren(dash)

        # Benutzerwidgets live aktualisieren, ohne die Konfiguration neu aufzubauen.
        for widget in self._custom_widgets.values():
            widget.refresh()
        # Inhalt und Raster erhalten eine konsistente Geometrie noch vor
        # Rückkehr aus refresh(), auch wenn kein Timer gepumpt wurde.
        self._arrange_grid()

    # ---------------------------------------------------- Schnellstempel
    def _stempel_erlaubt(self):
        """Schnellstempel nur mit Recht 'akt_personal_zeit' (Zeit-
        buchungen). Ohne Session (Boot/Tests) erlaubt."""
        session = getattr(self.app, "session", None)
        if session is None:
            return True
        try:
            return bool(session.darf("akt_personal_zeit"))
        except Exception:
            return True

    def _fill_stempel(self, dash):
        """Stempel-Kachel: nur aktiv, wenn dem Login ein Mitarbeiter
        zugeordnet ist UND das Recht 'akt_personal_zeit' besteht;
        Status-Zeile zeigt den aktuellen Zustand."""
        per = getattr(self.app, "personal_tab", None)
        m = None
        if per is not None and hasattr(per, "_portal_mitarbeiter"):
            try:
                m = per._portal_mitarbeiter()
            except Exception:
                m = None
        erlaubt = self._stempel_erlaubt()
        kachel_an = ("stempel" in (dash.get("kacheln") or []))
        self.stempel_frame.setVisible(kachel_an and erlaubt)
        hat = (m is not None) and erlaubt
        if not erlaubt:
            self.lbl_stempel_dot.setStyleSheet(
                "color: #8c8c8c; font-size: 13px; background: transparent;"
                "border: none;")
            self.lbl_stempel.setText(
                "Zeitbuchungen: ohne Berechtigung ausgeblendet.")
            self.lbl_stempel.setStyleSheet(
                "color: #8c8c8c; font-size: 13px; font-weight: 600;"
                "background: transparent; border: none;")
            for b in (self.b_stempel_kommen, self.b_stempel_pause,
                      self.b_stempel_gehen):
                b.setEnabled(False)
            return
        if m is None:
            self.lbl_stempel_dot.setStyleSheet(
                "color: #8c8c8c; font-size: 13px; background: transparent;"
                "border: none;")
            self.lbl_stempel.setText(
                "Kein Mitarbeiterkonto zugeordnet (Personal → Mitarbeiter "
                "→ Software-Konten).")
            self.lbl_stempel.setStyleSheet(
                "color: #8c8c8c; font-size: 13px; font-weight: 600;"
                "background: transparent; border: none;")
            for b in (self.b_stempel_kommen, self.b_stempel_pause,
                      self.b_stempel_gehen):
                b.setEnabled(False)
            return
        heute = date.today().isoformat()
        zeiten = [z for z in _zeiten_all()
                  if str(z.get("persnr")) == str(m.get("persnr"))
                  and z.get("datum") == heute]
        arbeit = next((z for z in zeiten if not z.get("bis")
                       and (z.get("typ") or "") == "arbeit"), None)
        pause = next((z for z in zeiten if not z.get("bis")
                      and (z.get("typ") or "") == "sonstige"
                      and z.get("pause_block")), None)
        if pause:
            txt, farbe = (f"In Pause seit {pause.get('von', '?')}",
                          ST_PARTIAL)
        elif arbeit:
            txt, farbe = (f"Eingestempelt seit {arbeit.get('von', '?')}",
                          ST_PAID)
        else:
            txt, farbe = "Nicht eingestempelt", TEXT_DIM
        self.lbl_stempel_dot.setStyleSheet(
            f"color: {farbe}; font-size: 13px; background: transparent;"
            "border: none;")
        self.lbl_stempel.setText(
            f"{m.get('name', m.get('persnr'))} · {txt}")
        self.lbl_stempel.setStyleSheet(
            "color: #dcdcdc; font-size: 13px; font-weight: 600;"
            "background: transparent; border: none;")
        # Button-Logik wie im Portal: Kommen nur aus (nicht eingestempelt),
        # Pause/Weiter + Gehen nur bei laufender Arbeit.
        self.b_stempel_kommen.setEnabled(hat and not arbeit)
        self.b_stempel_pause.setEnabled(hat and bool(arbeit))
        self.b_stempel_pause.setText("Weiter" if pause else "Pause")
        self.b_stempel_gehen.setEnabled(hat and bool(arbeit))

    # ---------------------------------------------------- Letzte Dokumente
    def _fill_server_docs(self, records, absent):
        if records is None:
            self._server_unavailable(self.docs_lay,absent);return
        self._clear_layout(self.docs_lay)
        if not records:
            empty=QLabel("Noch keine zentralen Dokumentstände vorhanden.")
            empty.setStyleSheet(f"color: {TEXT_FAINT}; padding: 8px 2px;")
            self.docs_lay.addWidget(empty);return
        from datetime import datetime
        from zoneinfo import ZoneInfo
        for rec in records:
            status=rec["status"]
            if status=="draft":label,farbe="Entwurf",TEXT_DIM
            elif status=="confirmed_internal":label,farbe="Intern bestätigt",ST_PARTIAL
            elif rec.get("archive_number"):label,farbe="Intern archiviert",ST_PARTIAL
            else:label,farbe="Entwurf",TEXT_DIM
            badge=f"<span style='color:{farbe}; background:transparent;'>{label}</span>"
            number=rec.get("number") or rec.get("kind") or "Auftragsentwurf"
            amount=_eur(rec["gross"]) if rec.get("gross") else "–"
            row=self._doc_row(number,rec["name"],badge,amount,rec)
            row.setProperty("serverRecentDoc",True)
            stamp=datetime.fromisoformat(rec["changed_at"]).astimezone(ZoneInfo("Europe/Berlin"))
            from html import escape
            row.setToolTip("<qt>"+escape(f"{number} · {label} · Serverstand {stamp:%d.%m.%Y %H:%M}")+"<br>"+escape(rec["name"])+"</qt>")
            self.docs_lay.addWidget(row)

    def _fill_docs(self, records):
        from core.beleg_regeln import anzeigebetrag, rueckzahlungsstaende
        rueck = rueckzahlungsstaende(records)
        self._clear_layout(self.docs_lay)

        def sort_key(r):
            d = _parse_date(r.get("datum", ""))
            u = r.get("uhrzeit", "")
            return (d or date.min, u if isinstance(u, str) else "")

        neueste = sorted(records, key=sort_key, reverse=True)[:3]
        if not neueste:
            empty = QLabel("Noch keine Dokumente vorhanden.")
            empty.setStyleSheet(f"color: {TEXT_FAINT}; padding: 8px 2px;")
            self.docs_lay.addWidget(empty)
            return
        for rec in neueste:
            status = rueck.get(rec.get("id"), (rec.get("status", ""),))[0]
            farbe = STATUS_COLORS.get(status, TEXT_DIM)
            label = STATUS_LABELS.get(status, status or "—")
            nummer = rec.get("rechnungsnummer", "") or "—"
            empf = (rec.get("empfaenger") or {}).get("name", "") or "—"
            badge = (f"<span style='color:{farbe};'>●</span> "
                     f"<span style='color:{farbe}; background:transparent;'>"
                     f"{label}</span>")
            row = self._doc_row(nummer, empf, badge,
                                _eur(anzeigebetrag(rec, rec.get("gesamtbetrag", 0))), rec)
            self.docs_lay.addWidget(row)

    def _doc_row(self, nummer, empf, badge_html, betrag, rec):
        row = QFrame()
        row.setStyleSheet(
            f"QFrame {{ border-bottom: 1px solid #2c2c2d; background: transparent; }}"
            f"QFrame:hover {{ background: {ROW_HOVER}; }}")
        h = QHBoxLayout(row)
        h.setContentsMargins(2, 7, 2, 7)
        h.setSpacing(10)
        l_num = QLabel(nummer)
        l_num.setTextFormat(Qt.PlainText)
        l_num.setStyleSheet(
            f"font-family: {MONO}; color: {TEXT_DIM}; border: none;"
            "background: transparent;")
        l_num.setFixedWidth(156)
        l_num.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        from html import escape
        l_num.setToolTip("<qt>"+escape(nummer)+"</qt>")
        l_empf = QLabel(empf)
        l_empf.setTextFormat(Qt.PlainText)
        l_empf.setStyleSheet("border: none; background: transparent;")
        l_empf.setMinimumWidth(100)
        l_empf.setToolTip("<qt>"+escape(empf)+"</qt>")
        h.addWidget(l_num)
        h.addWidget(l_empf, 1)
        badge = QLabel(badge_html)
        badge.setTextFormat(Qt.RichText)
        badge.setStyleSheet(
            f"font-family: {MONO}; font-size: 11px; border: none;"
            "background: transparent;")
        badge.setFixedWidth(108)
        badge.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.addWidget(badge)
        l_sum = QLabel(betrag)
        l_sum.setStyleSheet(
            f"font-family: {MONO}; border: none; background: transparent;")
        l_sum.setFixedWidth(116)
        l_sum.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(l_sum)
        row.setCursor(Qt.PointingHandCursor)
        row.mouseReleaseEvent = lambda event, r=rec: self._dokument_oeffnen(r)
        return row

    # ---------------------------------------------------- Fällig & überfällig
    def _fill_faellig(self, faellige):
        self._clear_layout(self.faell_lay)
        if not faellige:
            empty = QLabel("Keine fälligen Rechnungen in den nächsten 7 Tagen.")
            empty.setStyleSheet(f"color: {TEXT_FAINT}; padding: 4px 2px;")
            self.faell_lay.addWidget(empty)
            return
        for r, _, delta in faellige[:3]:
            if delta < 0:
                text, farbe = f"seit {-delta} Tagen", ST_PENDING
            elif delta == 0:
                text, farbe = "heute fällig", ST_PARTIAL
            else:
                text, farbe = f"in {delta} Tagen", TEXT_DIM
            label = (f"{r.get('rechnungsnummer', '')} · "
                     f"{(r.get('empfaenger') or {}).get('name', '')}")
            self.faell_lay.addWidget(self._row(label, text, farbe))

    # ------------------------------------------------------------ Warnungen
    def _fill_warnungen(self):
        self._clear_layout(self.warn_lay)
        stamm = load_artikelstamm()
        anzahl = 0
        for a in stamm:
            bestand = a.get("bestand")
            minb = a.get("min_bestand")
            if bestand is None or minb is None:
                continue
            if bestand <= minb:
                einheit = "Stk."
                self.warn_lay.addWidget(self._row(
                    a.get("name", ""),
                    f"Bestand: {bestand:g} {einheit}", ST_PENDING))
                anzahl += 1
        # TSE-Hinweis (immer, solange simuliert wird)
        self.warn_lay.addWidget(self._row(
            "TSE simuliert", "Prod. deaktiviert", ST_PENDING))
        anzahl += 1
        if anzahl == 1:                    # nur der TSE-Hinweis
            empty = QLabel("Keine Bestandswarnungen.")
            empty.setStyleSheet(f"color: {TEXT_FAINT}; padding: 4px 2px;")
            self.warn_lay.insertWidget(self.warn_lay.count() - 1, empty)

    # ---------------------------------------------------------- Diese Woche
    def _fill_woche(self, records, heute):
        self._clear_layout(self.wo_lay)
        start = heute - timedelta(days=6)

        def in_woche(s):
            d = _parse_date(s or "")
            return d is not None and start <= d <= heute

        belege = sum(1 for r in records if in_woche(r.get("datum", "")))
        neue_kunden = 0
        for k in load_kunden():
            if in_woche(k.get("angelegt_am", "")):
                neue_kunden += 1
        mahnungen = 0
        for r in records:
            from core.beleg_regeln import ist_eingang
            if ist_eingang(r):
                continue
            for m in r.get("mahnungen", []):
                if in_woche(m.get("datum", "")):
                    mahnungen += 1
        for label, wert in (("Belege erstellt", str(belege)),
                            ("Neue Kunden", str(neue_kunden)),
                            ("Mahnungen versendet", str(mahnungen))):
            self.wo_lay.addWidget(self._row(label, wert))

    # ------------------------------------------------- Umsatz-Balkendiagramm
    def _fill_chart(self, records, heute):
        """Umsatzchart aktualisieren, ohne das Qt-Layout neu zu erzeugen."""
        werte = _umsatz_letzte_sieben_tage(records, heute)
        max_v = max((v for _, v in werte), default=0.0)
        tage = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

        if not self._chart_balken:
            host = QWidget()
            host.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            h = QHBoxLayout(host)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(10)
            h.addStretch(1)
            for _ in range(7):
                col = QVBoxLayout()
                col.setSpacing(4)
                col.addStretch(1)
                bar = QFrame()
                bar.setObjectName("dashboardUmsatzBalken")
                col.addWidget(bar)
                lbl = QLabel()
                lbl.setAlignment(Qt.AlignCenter)
                lbl.setStyleSheet(f"font-size: 9.5px; color: {TEXT_DIM};")
                col.addWidget(lbl)
                wrap = QWidget()
                wrap.setLayout(col)
                wrap.setMinimumWidth(40)
                wrap.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
                h.addWidget(wrap, 1)
                self._chart_balken.append((bar, lbl))
            h.addStretch(1)
            self.chart_lay.addWidget(host, 1)

        for (tag, wert), (bar, lbl) in zip(werte, self._chart_balken):
            hoehe = int(round(wert / max_v * 84)) if max_v > 0 else 0
            bar.setFixedHeight(max(3, hoehe) if wert > 0 else 2)
            tooltip = f"{tage[tag.weekday()]} {tag.strftime('%d.%m.%Y')}: {_eur(wert)}"
            bar.setToolTip(tooltip)
            lbl.setText(tage[tag.weekday()])
            lbl.setToolTip(tooltip)
        self.lbl_chart_summe.setText(f"Σ {_eur(sum(v for _, v in werte))}")

    # ------------------------------------------------- Eigene Liste (Custom)
    def _eigene_liste_laden(self):
        """Die eigene Liste nur bei inhaltlichen Änderungen neu aufbauen.

        Der Filter läuft trotzdem immer: sein Suchtext kann sich ändern,
        ohne dass die gespeicherten Daten verändert wurden.
        """
        daten = _dash.load_tile_daten("eigene_liste")
        titel = daten.get("titel") or "Eigene Liste"
        spalten = daten.get("spalten") or ["Eintrag", "Notiz", "Status"]
        spalten = (list(spalten) + ["", "", ""])[:3]
        kopf = tuple(s or f"Spalte {i + 1}" for i, s in enumerate(spalten))
        zeilen = tuple(tuple((list(z) + ["", "", ""])[:3])
                       for z in (daten.get("eintraege") or []))
        stand = (titel, kopf, zeilen)
        if stand != self._eigene_liste_stand:
            from PySide6.QtCore import QSignalBlocker
            tree = self.tv_eigene
            scrollbar = tree.verticalScrollBar()
            pos = scrollbar.value()
            blocker = QSignalBlocker(tree)
            alt_updates = tree.updatesEnabled()
            tree.setUpdatesEnabled(False)
            try:
                self.lbl_eigene_titel.setText(titel)
                tree.setSortingEnabled(False)
                tree.setHeaderLabels(list(kopf))
                tree.clear()
                if zeilen:
                    tree.addTopLevelItems([QTreeWidgetItem(list(z)) for z in zeilen])
                tree.setSortingEnabled(True)
                self._eigene_liste_stand = stand
                scrollbar.setValue(pos)
            finally:
                tree.setUpdatesEnabled(alt_updates)
                del blocker
        self._eigene_filtern()

    def _eigene_filtern(self, *_):
        """Custom-Filter: freie Suche über alle Spalten der Liste."""
        q = self.e_eigene_filter.text().strip().lower()
        for i in range(self.tv_eigene.topLevelItemCount()):
            it = self.tv_eigene.topLevelItem(i)
            hay = " ".join(it.text(c) for c in
                           range(self.tv_eigene.columnCount())).lower()
            it.setHidden(bool(q) and q not in hay)

    def _eigene_verwalten(self):
        """Dialog: Titel, Spalten und Einträge der eigenen Liste
        bearbeiten (Custom-Element für jedes Dashboard)."""
        if self._server_dashboard_source is not None:
            return
        dlg = _EigeneListeDialog(self,
                                 _dash.load_tile_daten("eigene_liste"))
        if dlg.exec() == QDialog.Accepted:
            _dash.save_tile_daten("eigene_liste", dlg._daten)
            self._eigene_liste_laden()

    # ------------------------------------------------------------- Aktionen
    def _dokument_oeffnen(self, rec):
        if self._server_dashboard_source is not None:
            callback=getattr(self.app,"dashboard_document_preview",None)
            if callback and self._server_can("order-drafts"):callback(rec)
            return
        from ui.vorschau_dialog import VorschauDialog
        VorschauDialog(self.app, rec, self).exec()

    def _zu_auftraegen(self):
        if self._server_dashboard_source is not None and not self._server_can('order-drafts'):
            return
        self.app.tabs.setCurrentWidget(self.app.uebersicht_tab)

    def _neue_rechnung(self):
        """Direkt den DokumentEditor für eine Rechnung öffnen."""
        if self._server_dashboard_source is not None:
            available = getattr(self.app, 'dashboard_invoice_create_available', None)
            callback = getattr(self.app, 'dashboard_create_invoice', None)
            if available and callback and available():
                callback()
            return
        from ui.dokument_editor import DokumentEditor
        dlg = DokumentEditor(self.app, "Rechnung", parent=self)
        if dlg.exec() and dlg.created_record:
            self.refresh()

    def _neuer_kunde(self):
        if self._server_dashboard_source is not None:
            callback = getattr(self.app, 'dashboard_create_customer', None)
            available = getattr(self.app, 'dashboard_customer_create_available', None)
            if self._server_can('customers', 'write') and callback and available and available():
                callback()
            return
        self.app.tabs.setCurrentWidget(self.app.kunden_tab)
        if hasattr(self.app.kunden_tab, "neu"):
            self.app.kunden_tab.neu()

    def _zur_kasse(self):
        if self._server_dashboard_source is not None:
            available = getattr(self.app, 'dashboard_cash_available', None)
            callback = getattr(self.app, 'dashboard_go_cash', None)
            if available and callback and available():
                callback()
            return
        if getattr(self.app, "kasse_tab", None):
            self.app.tabs.setCurrentWidget(self.app.kasse_tab)

    def _kasse_oeffnen(self):
        # Öffnung immer über die Kasse – dort werden Verkaufsort und
        # ggf. Zahlterminal abgefragt.
        if self._server_dashboard_source is not None:
            return
        if getattr(self.app, "kasse_tab", None):
            self.app.tabs.setCurrentWidget(self.app.kasse_tab)
            self.app.kasse_tab._kasse_oeffnen()
            self.refresh()


def _zeiten_all():
    """Zeitbuchungen (lazy import, damit Dashboard ohne Personal-Modul
    ladbar bleibt)."""
    from core.payroll import daten as _daten
    return _daten.load_zeiten()


class DashboardEditorDialog(QDialog):
    """Anlegen/Bearbeiten eines Dashboards: Name, Kachel-Auswahl und
    Nutzer-Freigaben (leer = für alle sichtbar)."""

    def __init__(self, parent, name=None):
        super().__init__(parent)
        self.original_name = name
        self.ergebnis = None
        konf = _dash.load_konfig()
        alt = next((d for d in konf["dashboards"] if d["name"] == name),
                   None) if name else None
        self.setWindowTitle("Dashboard bearbeiten" if alt
                            else "Neues Dashboard")
        self.resize(640, 560)
        self.setMinimumSize(490, 410)
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(12)
        title = QLabel('Dashboard-Einstellungen')
        title.setStyleSheet('font-size: 17px; font-weight: 600; color: #f0f0f0;')
        v.addWidget(title)
        form = QFormLayout()
        self.e_name = QLineEdit((alt or {}).get("name", "") or
                                f"Dashboard {len(konf['dashboards']) + 1}")
        form.addRow('Dashboard-Name:', self.e_name)
        v.addLayout(form)

        pages = QTabWidget()
        pages.setDocumentMode(True)
        kacheln_page = QWidget()
        kv = QVBoxLayout(kacheln_page)
        from ui.bedienhinweise import als_kurzinfo
        self.kachel_liste = QListWidget()
        als_kurzinfo(self.kachel_liste, "Vordefinierte Bereiche ein- oder ausblenden. "
                     "Eigene Widgets werden direkt auf dem Dashboard mit dem Stift bearbeitet.")
        gewaehlt = set((alt or {}).get('kacheln') or _dash.STANDARD_KACHELN)
        for key, label in _dash.KACHEL_KATALOG:
            it = QListWidgetItem(label)
            it.setData(Qt.UserRole, key)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if key in gewaehlt else Qt.Unchecked)
            self.kachel_liste.addItem(it)
        kv.addWidget(self.kachel_liste, 1)
        pages.addTab(kacheln_page, 'System-Kacheln')

        share_page = QWidget()
        fv = QVBoxLayout(share_page)
        notice = QLabel('Ohne Häkchen: für alle Benutzer sichtbar.\n'
                        'Mit Häkchen: nur die ausgewählten Benutzer dürfen '
                        'dieses Dashboard öffnen. Persönliche Widget-Layouts '
                        'bleiben auch bei Freigaben getrennt.')
        notice.setWordWrap(True)
        notice.setStyleSheet('color: #acacac;')
        fv.addWidget(notice)
        self.freigaben_liste = QListWidget()
        freigaben = set((alt or {}).get('freigaben') or [])
        try:
            from core.auth import load_benutzer
            benutzer = [b.get('login', '') for b in load_benutzer()
                        if b.get('login')]
        except Exception:
            benutzer = []
        for login in sorted(benutzer):
            it = QListWidgetItem(login)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if login in freigaben else Qt.Unchecked)
            self.freigaben_liste.addItem(it)
        fv.addWidget(self.freigaben_liste, 1)
        pages.addTab(share_page, 'Benutzerfreigaben')
        v.addWidget(pages, 1)

        row = QHBoxLayout()
        b_ok = QPushButton("Speichern")
        b_ok.clicked.connect(self._speichern)
        b_abbruch = QPushButton("Abbrechen")
        b_abbruch.setProperty("class", "secondary")
        b_abbruch.clicked.connect(self.reject)
        row.addStretch()
        row.addWidget(b_abbruch)
        row.addWidget(b_ok)
        v.addLayout(row)

    def _speichern(self):
        name = self.e_name.text().strip()
        if not name:
            return QMessageBox.information(self, "Dashboard",
                                           "Namen angeben.")
        konf = _dash.load_konfig()
        gleich = [d for d in konf["dashboards"] if d["name"] == name
                  and d["name"] != self.original_name]
        if gleich:
            return QMessageBox.information(self, "Dashboard",
                                           "Name bereits vergeben.")
        kacheln = [self.kachel_liste.item(i).data(Qt.UserRole)
                   for i in range(self.kachel_liste.count())
                   if self.kachel_liste.item(i).checkState() == Qt.Checked]
        freigaben = [self.freigaben_liste.item(i).text()
                     for i in range(self.freigaben_liste.count())
                     if self.freigaben_liste.item(i).checkState()
                     == Qt.Checked]
        self.ergebnis = {"name": name,
                         "kacheln": kacheln or list(_dash.STANDARD_KACHELN),
                         "freigaben": freigaben}
        self.accept()


# ------------------------------------------------- Eigene Liste (Custom)
class _EigeneListeDialog(QDialog):
    """Titel, Spalten und Einträge der Dashboard-Kachel 'Eigene Liste'
    bearbeiten (3 Spalten, freie Zeilen)."""

    def __init__(self, parent, daten):
        super().__init__(parent)
        self.setWindowTitle("Eigene Liste verwalten")
        from ui.sizing import fit_to_screen
        fit_to_screen(self, 640, 560, min_w=520, min_h=440)
        self._daten = daten or {}
        v = QVBoxLayout(self)

        kopf = QFormLayout()
        self.e_titel = QLineEdit(self._daten.get("titel", "Eigene Liste"))
        kopf.addRow("Titel:", self.e_titel)
        self.e_sp1 = QLineEdit((self._daten.get("spalten")
                                or ["Eintrag", "Notiz", "Status"])[0])
        self.e_sp2 = QLineEdit((self._daten.get("spalten")
                                or ["", "", ""])[1] or "Notiz")
        self.e_sp3 = QLineEdit((self._daten.get("spalten")
                                or ["", "", ""])[2] or "Status")
        srow = QHBoxLayout()
        srow.addWidget(self.e_sp1)
        srow.addWidget(self.e_sp2)
        srow.addWidget(self.e_sp3)
        kopf.addRow("Spalten:", srow)
        v.addLayout(kopf)

        self.table = QTableWidget()
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(
            ["Spalte 1", "Spalte 2", "Spalte 3"])
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeToContents)
        for z in (self._daten.get("eintraege") or []):
            self._zeile(list(z) + ["", "", ""])
        v.addWidget(self.table, 1)

        brow = QHBoxLayout()
        b_add = QPushButton("Zeile hinzufügen")
        b_add.setProperty("class", "secondary")
        b_add.clicked.connect(lambda: self._zeile(["", "", ""]))
        b_del = QPushButton("Zeile löschen")
        b_del.setProperty("class", "ghost")
        b_del.clicked.connect(self._zeile_weg)
        brow.addWidget(b_add)
        brow.addWidget(b_del)
        brow.addStretch()
        b_ok = QPushButton("Übernehmen")
        b_ok.clicked.connect(self._ok)
        brow.addWidget(b_ok)
        v.addLayout(brow)

    def _zeile(self, werte):
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c, w in enumerate(werte[:3]):
            self.table.setItem(r, c, QTableWidgetItem(str(w or "")))

    def _zeile_weg(self):
        sel = sorted({i.row() for i in self.table.selectedIndexes()},
                     reverse=True)
        for r in sel:
            self.table.removeRow(r)

    def _ok(self):
        self._daten = {
            "titel": self.e_titel.text().strip() or "Eigene Liste",
            "spalten": [self.e_sp1.text().strip() or "Spalte 1",
                        self.e_sp2.text().strip() or "Spalte 2",
                        self.e_sp3.text().strip() or "Spalte 3"],
            "eintraege": [[(self.table.item(r, c).text()
                            if self.table.item(r, c) else "")
                           for c in range(3)]
                          for r in range(self.table.rowCount())],
        }
        self.accept()
