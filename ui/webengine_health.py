"""macOS-QtWebEngine-Vorprüfung ohne Gefährdung des Sortware-Hauptprozesses.

Ein nativer Crash beim Laden von Chromium lässt sich mit try/except nicht
abfangen. Darum wird einmal pro Laufzeit in einem *separaten* Qt-Prozess
geprüft, ob ein QWebEngineView eine lokale HTML-Seite laden kann. Erst nach
einem erfolgreichen Test wird die echte Ansicht im Sortware-Fenster erstellt.

Die Prüfung verwendet weder Netzwerk noch Dokument-/Kundendaten. Sie ist
asynchron (QProcess); der GUI-Thread bleibt reaktionsfähig. Ein bestandener
Test kann einen späteren nativen Treiberfehler nicht vollständig ausschließen.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys

_PROJEKT = Path(__file__).resolve().parents[1]
_status: tuple[bool, str] | None = None
_process = None
_timer = None
_callbacks = []


def _probe_command():
    """Quellcode- und PyInstaller-Builds auf demselben Pfad unterstützen."""
    if getattr(sys, 'frozen', False):
        return sys.executable, ['--sortware-webengine-probe']
    return sys.executable, ['-m', 'ui.webengine_health', '--probe']


def _modus():
    # Bei einem defekten macOS-Grafiktreiber kann der Nutzer sofort wieder
    # auf den Browser ausweichen, ohne Dateien/Benutzerdaten zu verändern.
    modus = os.environ.get('SORTWARE_WEBENGINE_MODE', 'auto').strip().lower()
    return modus if modus in {'auto', 'browser'} else 'auto'


def pruefe_webengine(callback):
    """callback(ok: bool, meldung: str) nach nicht-blockierender Prüfung.

    Windows/Linux verwenden das bisherige native Verhalten; unter macOS ist
    die native Integration voreingestellt und der Browser nur ein Fallback.
    """
    global _process, _timer
    if sys.platform != 'darwin':
        callback(True, '')
        return
    if _modus() == 'browser':
        callback(False, 'Browsermodus wurde über SORTWARE_WEBENGINE_MODE gewählt.')
        return
    if _status is not None:
        callback(*_status)
        return
    _callbacks.append(callback)
    if _process is not None:
        return  # Gleichzeitige Aufrufe teilen sich denselben sicheren Test.

    try:
        from PySide6.QtCore import QProcess, QTimer
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            raise RuntimeError('QApplication wurde noch nicht gestartet')
        process = QProcess(app)
        process.setProcessChannelMode(QProcess.MergedChannels)
        process.setWorkingDirectory(str(_PROJEKT))
        timer = QTimer(app)
        timer.setSingleShot(True)
        _process, _timer = process, timer

        def complete(ok, reason):
            global _process, _timer, _status
            if _process is not process:
                return  # errorOccurred und finished können beide eintreffen.
            _process, _timer = None, None
            timer.stop()
            if process.state() != QProcess.NotRunning:
                process.kill()
            _status = (bool(ok), str(reason))
            pending = list(_callbacks)
            _callbacks.clear()
            process.deleteLater()
            timer.deleteLater()
            for cb in pending:
                cb(*_status)

        def finished(code, status):
            if code == 0 and status == QProcess.NormalExit:
                complete(True, '')
            else:
                details = bytes(process.readAllStandardOutput()).decode('utf-8', 'replace').strip()
                msg = f'QtWebEngine-Vorprüfung beendet (Code {code}).'
                if details:
                    msg += '\n' + details[-650:]
                complete(False, msg)

        def failed(_error):
            complete(False, 'QtWebEngine-Vorprüfung konnte nicht gestartet werden: '
                     + process.errorString())

        process.finished.connect(finished)
        process.errorOccurred.connect(failed)
        timer.timeout.connect(lambda: complete(False, 'QtWebEngine-Vorprüfung hat nicht reagiert (12 s).'))
        program, args = _probe_command()
        process.start(program, args)
        timer.start(12_000)
    except Exception as exc:  # Kein Qt verfügbar oder Vorprüfung nicht startbar.
        _process, _timer = None, None
        _finish_error(f'QtWebEngine-Vorprüfung nicht verfügbar: {exc}')


def _finish_error(reason):
    global _status
    _status = (False, reason)
    pending = list(_callbacks)
    _callbacks.clear()
    for callback in pending:
        callback(False, reason)


def main_probe():
    """Kleiner isolierter Qt-Helferprozess; keine Netzwerk-Anfrage."""
    from PySide6.QtCore import Qt, QTimer, QUrl, QCoreApplication
    from PySide6.QtWidgets import QApplication

    # Muss vor der QApplication erfolgen, auch bei isoliertem Start.
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
    app = QApplication([sys.argv[0]])
    try:
        from PySide6.QtWebEngineWidgets import QWebEngineView
    except (ImportError, OSError) as exc:
        print(f'PySide6-WebEngine fehlt oder kann nicht geladen werden: {exc}', flush=True)
        return 4

    view = QWebEngineView()
    view.resize(64, 64)
    # Es ist ein echtes, aber außerhalb des sichtbaren Bereichs liegendes
    # Fenster: QtWebEngine muss einen Renderprozess starten können.
    view.move(-10000, -10000)
    result = {'code': 5}

    def complete(code):
        result['code'] = code
        view.close()
        app.quit()

    view.loadFinished.connect(lambda ok: complete(0 if ok else 6))
    view.page().renderProcessTerminated.connect(lambda *_: complete(7))
    QTimer.singleShot(8_000, lambda: complete(8))
    view.show()
    view.setHtml('<!doctype html><html><body>Sortware WebEngine Test</body></html>',
                 QUrl('about:blank'))
    app.exec()
    return result['code']


if __name__ == '__main__':
    if '--probe' not in sys.argv:
        raise SystemExit('Nur mit --probe aufrufbar')
    raise SystemExit(main_probe())
