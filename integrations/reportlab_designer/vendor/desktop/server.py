"""Backend-Server der Oberfläche in einem Hintergrund-Thread betreiben.

Die Desktop-Shell startet denselben FastAPI-Stack wie ``python -m app.main``,
aber auf einem freien Port – läuft bereits eine Entwicklungssitzung auf 8765,
nimmt die Anwendung einen anderen Port, statt zu scheitern.
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Optional

import uvicorn

PREFERIERTER_PORT = 8765          # Port der Kommandozeilenversion
HOST = "127.0.0.1"                # ausdrücklich nur lokal erreichbar


def port_frei(port: int, host: str = HOST) -> bool:
    """Prüfen, ob ``port`` auf ``host`` gebunden werden kann.

    Ausdrücklich **ohne** ``SO_REUSEADDR``: unter Windows erlaubt diese
    Option das Binden auf einem bereits belegten Port – die Prüfung würde
    dann immer „frei“ melden.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def freier_port(host: str = HOST) -> int:
    """Einen freien TCP-Port durch kurzes Binden ermitteln."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


class DesignServer:
    """Lokalen HTTP-Server starten/stoppen und die Basis-URL liefern."""

    def __init__(self, port: Optional[int] = None, host: str = HOST) -> None:
        self.host = host
        if port:
            self.port = int(port)
        else:
            self.port = (PREFERIERTER_PORT if port_frei(PREFERIERTER_PORT)
                         else freier_port())
        self._server: Optional[uvicorn.Server] = None
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------ Zustand

    @property
    def url(self) -> str:
        """Basis-URL der Oberfläche."""
        return f"http://{self.host}:{self.port}"

    @property
    def laeuft(self) -> bool:
        return bool(self._server is not None and self._server.started)

    # ------------------------------------------------------------- Start

    def start(self, timeout: float = 20.0) -> str:
        """Server hochfahren und warten, bis er antwortet.

        Läuft bei Problemen (z. B. Port belegt) eine ``RuntimeError`` mit
        deutscher Meldung auf – die Shell zeigt sie als Dialog an.
        """
        if self.laeuft:
            return self.url

        from app.main import app as fastapi_app   # spät: nur beim Start nötig

        config = uvicorn.Config(
            fastapi_app,
            host=self.host,
            port=self.port,
            ws="none",                 # der Designer braucht keine WebSockets
            log_level="warning",
            access_log=False,
            use_colors=False,           # pythonw has no console/isatty stream
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(
            target=self._server.run, daemon=True, name="designer-http",
        )
        self._thread.start()

        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self._server.started:
                return self.url
            if not self._thread.is_alive():
                break
            time.sleep(0.05)
        self.stop(timeout=1.0)
        raise RuntimeError(
            f"Der Server auf {self.url} konnte nicht gestartet werden. "
            "Porteventuell von einem anderen Programm belegt – bitte über "
            "„python -m app.main“ prüfen."
        )

    # -------------------------------------------------------------- Stopp

    def stop(self, timeout: float = 5.0) -> None:
        """Server sauber beenden (blockiert höchstens ``timeout`` Sekunden)."""
        server, thread = self._server, self._thread
        self._server = None
        self._thread = None
        if server is None:
            return
        try:
            server.should_exit = True
        except Exception:  # noqa: BLE001 – lauft schon nicht mehr
            pass
        if thread is not None and thread.is_alive():
            thread.join(timeout)
