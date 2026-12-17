"""Kartenterminals: Simulation + echte SumUp-Solo-Anbindung (Cloud API).

SimuliertesTerminal bleibt unverändert (Testbetrieb). SumUpTerminal
koppelt einen gepaarten Solo-Reader über die SumUp Cloud API
(core/sumup.py) und ist plattformunabhängig (Windows/Linux/macOS) –
Bluetooth oder SDKs sind dafür nicht nötig.

Echte Terminals werden aus settings.json geladen
(settings['sumup_readers']: [{name, reader_id}, ...]).
"""
import time
import uuid
import random
from datetime import datetime

from PySide6.QtCore import Qt, QObject, QThread, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QDialog, QVBoxLayout, QLabel, QPushButton

from core import sumup as sumup_api

# NEU: realistische Kartenarten/Verfahren wie auf einem echten Kundenbeleg
KARTENARTEN = [
    ("girocard", "Contactless"), ("girocard", "Chip"),
    ("Visa", "Contactless"), ("Visa Debit", "Contactless"),
    ("Mastercard", "Contactless"), ("Mastercard Debit", "Chip"),
    ("V PAY", "Chip"), ("Maestro", "Contactless"),
    ("girocard", "Apple Pay"), ("Visa", "Google Pay"),
]


def simuliere_kartendaten(betrag):
    art, verfahren = random.choice(KARTENARTEN)
    return {
        "kartenart": art,
        "verfahren": verfahren,
        "pan_maskiert": "#" * 12 + f"{random.randint(0, 9999):04d}",
        "genehmigung": f"{random.randint(100000, 999999)}",
        "terminal_id": f"{random.randint(10000000, 99999999)}",
        "trace_nr": f"{random.randint(100000, 999999)}",
        "as_zeit": datetime.now().strftime("%d.%m. %H:%M"),
        "betrag": round(betrag, 2),
    }


class SimuliertesTerminal:
    def __init__(self, name, modell, protokoll):
        self.name, self.modell, self.protokoll = name, modell, protokoll
        self.verbunden = False
        self.transaktionen = []

    def verbinden(self):
        self.verbunden = True
        return True

    def trennen(self):
        self.verbunden = False

    def neue_transaktions_id(self):
        return (f"TX-{datetime.now().strftime('%Y%m%d%H%M%S')}-"
                f"{uuid.uuid4().hex[:6].upper()}")


class SumUpTerminal:
    """Echter SumUp-Solo-Reader über die Cloud API.

    'verbunden' spiegelt den letzten bekannten API-Status ('paired').
    verbinden() prüft den Status live gegen die API.
    """

    def __init__(self, name, reader_id, modell="SumUp Solo",
                 protokoll="SumUp Cloud API"):
        self.name = name
        self.reader_id = reader_id
        self.modell = modell or "SumUp Solo"
        self.protokoll = protokoll
        self.verbunden = False
        self.transaktionen = []
        self._fehler = ""

    @property
    def fehler(self):
        return self._fehler

    def _konfig(self):
        k = sumup_api.load_konfig()
        fehler = sumup_api.konfig_fehler(k)
        if fehler:
            raise sumup_api.SumUpFehler(fehler)
        return k

    def verbinden(self):
        """Status des Readers live prüfen; True bei 'paired'."""
        self._fehler = ""
        try:
            k = self._konfig()
            client = sumup_api.SumUpClient(k["api_key"])
            reader = client.reader_status(k["merchant_code"], self.reader_id)
            status = (reader.get("status") or "").lower()
            if status == "paired":
                self.verbunden = True
            else:
                self.verbunden = False
                self._fehler = f"Reader-Status: {status or 'unbekannt'}"
        except sumup_api.SumUpFehler as exc:
            self.verbunden = False
            self._fehler = str(exc)
        return self.verbunden

    def trennen(self):
        """Nur lokal abmelden (der Reader bleibt am SumUp-Konto gepaart)."""
        self.verbunden = False

    def neue_transaktions_id(self):
        return (f"TX-{datetime.now().strftime('%Y%m%d%H%M%S')}-"
                f"{uuid.uuid4().hex[:6].upper()}")


STANDARD_TERMINALS = [
    SimuliertesTerminal("Kasse 1", "Ingenico Move/5000", "ZVT (simuliert)"),
    SimuliertesTerminal("Kasse 2", "Verifone V400m", "ZVT (simuliert)"),
    SimuliertesTerminal("Mobil", "SumUp Air", "SumUp-SDK (simuliert)"),
    SimuliertesTerminal("Theke", "Zettle Reader 2", "Zettle-SDK (simuliert)"),
]


def verbinde_terminals(terminals):
    """Alle angegebenen Terminals verbinden (z. B. beim Kasse öffnen).

    Simulationsterminals verbinden sich sofort; echte SumUp-Reader
    werden per Cloud-API-Statuscheck verbunden (kurzer Netzaufruf je
    Reader, Fehler beenden nicht den ganzen Durchlauf). Rückgabe: Liste
    fehlgeschlagener Terminals als (name, fehler)-Paare.
    """
    fehler = []
    for t in terminals or []:
        try:
            if not t.verbunden:
                t.verbinden()
        except Exception as exc:        # Netzwerkfehler etc. abfangen
            try:
                t.verbunden = False
            except Exception:
                pass
            fehler.append((getattr(t, "name", "?"), str(exc)))
            continue
        if not t.verbunden and getattr(t, "fehler", ""):
            fehler.append((getattr(t, "name", "?"), t.fehler))
    return fehler


def lade_terminals():
    """Alle Terminals für die Kasse: echte SumUp-Reader (Settings) +
    die Simulationsterminals.

    Liefert geteilte Instanzen (Cache) – Status 'verbunden' und das
    Transaktionslog überleben damit Tab-Wechsel/Refreshs. Der Cache wird
    ungültig, sobald sich die Reader-Liste in den Einstellungen ändert.
    """
    global _terminal_cache, _terminal_cache_key
    echte = []
    try:
        k = sumup_api.load_konfig(include_secrets=False)
    except Exception:
        k = {}
    reader_liste = [r for r in (k.get("readers") or [])
                    if (r.get("reader_id") or "").strip()]
    key = tuple((r.get("name", ""), r["reader_id"].strip())
                for r in reader_liste)
    if _terminal_cache is not None and key == _terminal_cache_key:
        return list(_terminal_cache)
    for r in reader_liste:
        echte.append(SumUpTerminal(
            (r.get("name") or "SumUp Solo").strip(),
            r["reader_id"].strip()))
    _terminal_cache = echte + list(STANDARD_TERMINALS)
    _terminal_cache_key = key
    return list(_terminal_cache)


_terminal_cache = None
_terminal_cache_key = None


class SumUpZahlungsArbeiter(QObject):
    """Hintergrund-Worker (in QThread): Checkout starten, auf Abschluss
    warten, ggf. abbrechen. Ergebnis wird per Signal gemeldet."""

    fertig = Signal(object)          # (erfolgreich, kartendaten, fehler)

    def __init__(self, terminal, betrag, referenz=None):
        super().__init__()
        self.terminal = terminal
        self.betrag = betrag
        self.referenz = referenz
        self.abgebrochen = False

    def _client_und_konfig(self):
        k = sumup_api.load_konfig()
        fehler = sumup_api.konfig_fehler(k)
        if fehler:
            raise sumup_api.SumUpFehler(fehler)
        return sumup_api.SumUpClient(k["api_key"]), k

    def ausfuehren(self):
        """Kompletter Ablauf; Ergebnis per fertig-Signal melden."""
        try:
            client, k = self._client_und_konfig()
            checkout = client.create_checkout(
                k["merchant_code"], self.terminal.reader_id, self.betrag,
                affiliate_key=k.get("affiliate_key") or None,
                referenz=self.referenz)
            checkout_id = (checkout.get("id")
                           or checkout.get("client_transaction_id") or "")
            if not checkout_id:
                raise sumup_api.SumUpFehler(
                    "SumUp hat keine Checkout-ID geliefert.")
            if self.abgebrochen:        # Nutzer war schneller als die API
                client.terminate_checkout(k["merchant_code"],
                                          self.terminal.reader_id)
                self.fertig.emit((False, None, "abgebrochen"))
                return
            status, checkout = sumup_api.warte_auf_abschluss(
                client, k["merchant_code"], self.terminal.reader_id,
                checkout_id, timeout_s=90, intervall_s=2.0,
                schlafen=self._schlafen)
            if self.abgebrochen and status == "timeout":
                self.fertig.emit((False, None, "abgebrochen"))
                return
            if status == "successful":
                self.fertig.emit((True,
                                  sumup_api.checkout_zu_kartendaten(
                                      checkout, betrag=self.betrag), ""))
                return
            grund = (checkout.get("failure_reason")
                     or checkout.get("next_step") or "")
            if grund:
                self.fertig.emit((False, None,
                                  f"Zahlung nicht erfolgreich ({grund})"))
            else:
                self.fertig.emit((False, None, "Zahlung nicht erfolgreich."))
        except sumup_api.SumUpFehler as exc:
            self.fertig.emit((False, None, str(exc)))
        except Exception as exc:        # unerwartete Fehler auffangen
            self.fertig.emit((False, None, f"Unbekannter Fehler: {exc}"))

    def _schlafen(self, sekunden):
        """Wartezeit in kleinen Häppchen, damit ein Abbruchwunsch schnell
        berücksichtigt wird."""
        ende = time.monotonic() + sekunden
        while not self.abgebrochen and time.monotonic() < ende:
            time.sleep(min(0.2, max(0.0, ende - time.monotonic())))

    def abbrechen(self):
        """Vom GUI-Thread aufgerufen: Polling abbrechen + Terminate."""
        self.abgebrochen = True
        try:
            client, k = self._client_und_konfig()
            client.terminate_checkout(k["merchant_code"],
                                      self.terminal.reader_id)
        except Exception:
            pass                    # Terminate ist best effort


class KartenzahlungDialog(QDialog):
    SCHRITTE = ["Verbindung zum Terminal wird aufgebaut...",
                "Betrag wird übertragen...", "Bitte Karte vorlegen...",
                "Karte wird gelesen...", "Autorisierung bei der Bank..."]

    def __init__(self, terminal, betrag, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Kartenzahlung – {terminal.name}")
        self.setModal(True)
        self.setMinimumWidth(420)
        self.terminal, self.betrag = terminal, betrag
        self.erfolgreich = False
        self.transaktions_id = None
        self.kartendaten = None            # NEU
        self._step = 0
        self._cancelled = False
        self._thread = None
        self._arbeiter = None
        lay = QVBoxLayout(self)
        info = QLabel(f"{terminal.modell}  ({terminal.protokoll})")
        info.setStyleSheet("color: #8a8a8a;")
        lay.addWidget(info)
        lbl = QLabel(f"{betrag:.2f} EUR")
        f = QFont(); f.setPointSize(22); f.setBold(True)
        lbl.setFont(f); lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(lbl)
        self.lbl_status = QLabel("Zahlung wird gestartet...")
        self.lbl_status.setAlignment(Qt.AlignCenter)
        self.lbl_status.setMinimumHeight(56)
        lay.addWidget(self.lbl_status)
        self.btn_cancel = QPushButton("Abbrechen")
        self.btn_cancel.clicked.connect(self._cancel)
        lay.addWidget(self.btn_cancel)

        if isinstance(terminal, SumUpTerminal):
            self._start_echt()
        else:
            QTimer.singleShot(600, self._next)

    # ------------------------------------------------ Simulation (wie bisher)
    def _cancel(self):
        self._cancelled = True
        if self._thread is not None:
            self._arbeiter.abbrechen()      # Terminate + Polling-Abbruch
            self.lbl_status.setText("Zahlung wird abgebrochen...")
            self.btn_cancel.setEnabled(False)
            return
        self.reject()

    def _next(self):
        if self._cancelled:
            return
        if self._step < len(self.SCHRITTE):
            self.lbl_status.setText(self.SCHRITTE[self._step])
            self._step += 1
            QTimer.singleShot(random.randint(500, 1100), self._next)
            return
        if random.random() < 0.92:
            self.erfolgreich = True
            self.transaktions_id = self.terminal.neue_transaktions_id()
            self.kartendaten = simuliere_kartendaten(self.betrag)   # NEU
            self.terminal.transaktionen.append(
                {"id": self.transaktions_id, "betrag": self.betrag,
                 "zeit": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
                 "status": "OK",
                 "kartenart": self.kartendaten["kartenart"]})
            self.lbl_status.setText(
                f"ZAHLUNG ERFOLGREICH\n{self.kartendaten['kartenart']} "
                f"({self.kartendaten['verfahren']})\n{self.transaktions_id}")
            self.lbl_status.setStyleSheet("color: #4caf7d; font-weight: bold;")
            self.btn_cancel.setText("Fertig")
            self.btn_cancel.clicked.disconnect()
            self.btn_cancel.clicked.connect(self.accept)
            QTimer.singleShot(1500, self.accept)
        else:
            self.terminal.transaktionen.append(
                {"id": "-", "betrag": self.betrag,
                 "zeit": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
                 "status": "ABGELEHNT"})
            self.lbl_status.setText("ZAHLUNG ABGELEHNT (simuliert)")
            self.lbl_status.setStyleSheet("color: #e05c5c; font-weight: bold;")
            self.btn_cancel.setText("Schließen")

    # ------------------------------------------------ echt (SumUp Cloud API)
    def _start_echt(self):
        """Checkout in einem Hintergrund-Thread starten und pollen."""
        self.lbl_status.setText("Betrag wird an das Terminal übertragen...")
        self._arbeiter = SumUpZahlungsArbeiter(self.terminal, self.betrag)
        self._thread = QThread(self)
        self._arbeiter.moveToThread(self._thread)
        self._thread.started.connect(self._arbeiter.ausfuehren)
        self._arbeiter.fertig.connect(self._on_echt_fertig)
        self._arbeiter.fertig.connect(self._thread.quit)
        self._thread.finished.connect(self._thread.deleteLater)
        self._thread.start()

    def _on_echt_fertig(self, ergebnis):
        erfolgreich, kartendaten, fehler = ergebnis
        if fehler == "abgebrochen":
            self.reject()
            return
        if erfolgreich:
            self._zeige_erfolg(kartendaten)
        else:
            self._zeige_fehler(fehler)

    def _zeige_erfolg(self, kartendaten):
        self.erfolgreich = True
        self.kartendaten = kartendaten
        self.transaktions_id = kartendaten.get("trace_nr") or \
            self.terminal.neue_transaktions_id()
        self.terminal.transaktionen.append(
            {"id": self.transaktions_id, "betrag": self.betrag,
             "zeit": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
             "status": "OK",
             "kartenart": kartendaten.get("kartenart", "Kartenzahlung")})
        self.lbl_status.setText(
            f"ZAHLUNG ERFOLGREICH\n{kartendaten.get('kartenart', '')} "
            f"({kartendaten.get('verfahren', '')})\n{self.transaktions_id}")
        self.lbl_status.setStyleSheet("color: #4caf7d; font-weight: bold;")
        self.btn_cancel.setText("Fertig")
        self.btn_cancel.clicked.disconnect()
        self.btn_cancel.clicked.connect(self.accept)
        QTimer.singleShot(1500, self.accept)

    def _zeige_fehler(self, fehler):
        self.terminal.transaktionen.append(
            {"id": "-", "betrag": self.betrag,
             "zeit": datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
             "status": "ABGELEHNT"})
        self.lbl_status.setText(f"ZAHLUNG NICHT ERFOLGREICH\n{fehler}")
        self.lbl_status.setStyleSheet("color: #e05c5c; font-weight: bold;")
        self.btn_cancel.setText("Schließen")
        self.btn_cancel.setEnabled(True)
        try:
            self.btn_cancel.clicked.disconnect()
        except TypeError:
            pass
        self.btn_cancel.clicked.connect(self.reject)

    def closeEvent(self, event):
        # Fenster schließen = laufende echte Zahlung abbrechen
        if self._thread is not None and self._thread.isRunning():
            self._arbeiter.abbrechen()
            self._thread.quit()
            self._thread.wait(5000)
        event.accept()
