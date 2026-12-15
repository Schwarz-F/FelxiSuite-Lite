"""Datenfreie Laufzeitdiagnose fuer Sortware.

Standardmaessig aktiv (kleiner Textlog), damit Hänger auf Windows auch
ohne richtig gesetzte Umgebungsvariablen untersucht werden koennen.
SORTWARE_PERF_LOG=0 deaktiviert; SORTWARE_PERF_LOG_PATH kann den Zielpfad
setzen. Es werden ausschließlich festgelegte Messpunkttitel und Zeiten
notiert, keine Inhalte aus Kundendaten, Belegen oder Zugangsdaten.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import tempfile
import threading
import time


class PerformanceLog:
    def __init__(self, enabled=None):
        if enabled is None:
            option = os.environ.get('SORTWARE_PERF_LOG', '').strip().lower()
            enabled = option not in ('0', 'off', 'false', 'no')
        self.enabled = bool(enabled)
        self._start = time.perf_counter()
        self._lock = threading.Lock()
        self._events = []
        self.last_path = None

    def record(self, label, duration_ms, threshold_ms=0):
        if not self.enabled or duration_ms < threshold_ms:
            return
        # Jede Meldung muss ein statisches Abschnittslabel sein, kein
        # Kundenname, Dokumentnummer oder freier Dialogtext.
        label = ''.join(c for c in str(label) if c.isalnum() or c in ' ._-äöüÄÖÜ')[:90]
        with self._lock:
            self._events.append((label, round(float(duration_ms), 2)))

    @contextmanager
    def section(self, label, threshold_ms=0):
        if not self.enabled:
            yield
            return
        started = time.perf_counter()
        try:
            yield
        finally:
            self.record(label, (time.perf_counter() - started) * 1000,
                        threshold_ms=threshold_ms)

    @staticmethod
    def _candidates():
        explicit = os.environ.get('SORTWARE_PERF_LOG_PATH', '').strip()
        if explicit:
            yield Path(explicit).expanduser()
            return
        from core.storage import data_dir
        yield Path(data_dir()) / 'logs' / 'performance.log'
        # Windows-Rechner können das Datenverzeichnis schreibgeschützt
        # eingebunden haben. In dem Fall bleibt die Diagnose verfügbar.
        local = os.environ.get('LOCALAPPDATA')
        if local:
            yield Path(local) / 'FelxiSuite' / 'logs' / 'performance.log'
        yield Path(tempfile.gettempdir()) / 'FelxiSuite' / 'performance.log'

    def flush(self, title='Programmstart'):
        if not self.enabled:
            return None
        with self._lock:
            events, self._events = self._events, []
        if not events:
            return self.last_path
        stamp = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
        # Keinerlei beleg-/kundenbezogene Werte protokollieren.
        content = '\n[' + stamp + '] ' + str(title)[:90] + '\n'
        for label, elapsed in events:
            content += f'  {label}: {elapsed:.1f} ms\n'
        error = None
        for target in self._candidates():
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('a', encoding='utf-8') as output:
                    output.write(content)
                self.last_path = str(target)
                return self.last_path
            except OSError as exc:
                error = exc
        # Nicht stillschweigend verschlucken: STDERR ist im Terminal
        # sichtbar, selbst wenn kein Log geschrieben werden konnte.
        print(f'Performance-Log konnte nicht gespeichert werden: {error}',
              file=sys.stderr)
        return None
