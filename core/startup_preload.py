"""Reine Modulimport-Vorbereitung während der Anmeldung.

Die BelegApp wird weiterhin ausschließlich nach erfolgreicher Anmeldung
im GUI-Hauptthread konstruiert. Die Hintergrundphase lädt nur Python-Module
und erstellt weder QWidget-Instanzen noch Datenbank-Transaktionen.
"""
import threading
import time


class ModulVorbereitung:
    """Einen Modulimport im Hintergrund durchführen, ohne GUI-Aufrufe."""

    def __init__(self, importieren=None):
        self._importieren = importieren or self._app_importieren
        self._thread = None
        self._fertig = threading.Event()
        self.fehler = None
        self.dauer_ms = 0.0

    @staticmethod
    def _app_importieren():
        import app  # noqa: F401 - nur Klassen laden, keine Widgets bauen

    def starten(self):
        """Nur einmal starten, auch bei mehrfachen Qt-Timer-Signalen."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._ausfuehren,
                                        name="SortwareModulVorbereitung",
                                        daemon=False)
        self._thread.start()

    def _ausfuehren(self):
        begonnen = time.perf_counter()
        try:
            self._importieren()
        except Exception as exc:  # der Mainthread macht bei Fehler den Originalimport
            self.fehler = exc
        finally:
            self.dauer_ms = (time.perf_counter() - begonnen) * 1000
            self._fertig.set()

    def warten(self, ereignisse=None):
        """Auf Worker warten; optional Splash-Animation im GUI-Thread bedienen."""
        if self._thread is None:
            return
        while not self._fertig.wait(0.04):
            if ereignisse is not None:
                ereignisse()
        self._thread.join()
