#!/usr/bin/env python3
"""Einstiegspunkt von FelxiSuite Lite."""
import os
import sys
import time
import json
from contextlib import ExitStack
from pathlib import Path

# Fruehester Python-Messpunkt. Die Zeit VOR dem Interpreterstart kann
# Python nicht selbst erfassen; sie ist bei Windows-Startproblemen separat
# (z.B. Antivirus, Netzwerkfreigabe) zu beachten.
_PYTHON_ENTRY = time.perf_counter()

from ui.sizing import app_icon, enable_high_dpi, set_windows_app_id

# Muss vor der QApplication passieren (High-DPI-Skalierung)
enable_high_dpi()

from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QTimer

from ui.app_styles import build_app_qss


# Optionalpakete werden mit find_spec geprüft: Importieren vor dem Login
# kann mehrere Sekunden dauern und lädt Module, die dort nicht gebraucht werden.
from importlib.util import find_spec


def _argv_wert(flag, argv=None):
    """``--flag <wert>`` bzw. ``--flag=<wert>`` lesen -> ``(wert, fehler)``.

    ``wert`` ist None, wenn das Flag nicht kam; ``fehler`` ist ein Text,
    wenn die Angabe unbrauchbar war - dann wird NICHT gestartet, sonst
    würde der Nutzer etwas sehen, in dem sein Auftrag still fehlt."""
    liste = list(sys.argv[1:] if argv is None else argv)
    wert = None
    i = 0
    while i < len(liste):
        arg = liste[i]
        if arg == flag:
            if i + 1 >= len(liste):
                return None, f"{flag} braucht einen Dateipfad"
            wert = liste[i + 1]
            i += 2
            continue
        if arg.startswith(flag + "="):
            wert = arg.split("=", 1)[1]
            i += 1
            continue
        i += 1
    if not wert:
        return None, ""
    return os.path.abspath(os.path.expanduser(wert)), ""


def layout_ersatz_aus_argv(argv=None):
    """``--layout <datei>`` aus der Kommandozeile lesen (Vorschau).

    Damit startet der PySide6 UI Designer einen ZWEITEN Prozess, der
    einen Layout-Entwurf mit den echten Daten zeigt - das laufende
    Programm behält seine eigene Datei.

    Liefert ``(pfad, fehler)``: ``pfad`` ist None, wenn kein
    ``--layout`` übergeben wurde."""
    return _argv_wert("--layout", argv)


def baum_ersatz_aus_argv(argv=None):
    """``--baum <datei>`` aus der Kommandozeile lesen (Designeraufnahme).

    Nach dem Login wird der Widget-Baum der Oberfläche in diese Datei
    geschrieben und das Fenster sofort geschlossen - der Designer liest
    den Abzug, um die bestehende Oberfläche vollständig visuell
    bearbeiten zu können (ohne die Module der Software zu importieren).

    Liefert ``(pfad, fehler)`` wie ``layout_ersatz_aus_argv``."""
    return _argv_wert("--baum", argv)


def _baum_aufnehmen(win, ziel, layout_pfad):
    """Widget-Baum schreiben. Liefert '' oder eine Meldung für den Nutzer."""
    try:
        from core import ui_layout
        from ui import layout_spiegel
        knoten, abgeschnitten = layout_spiegel.baum_exportieren(win)
        quelle = layout_pfad or ui_layout.pfad()
        ui_layout.baum_schreiben(ziel, knoten, quelle=quelle,
                                 abgeschnitten=abgeschnitten)
    except Exception as exc:                    # noqa: BLE001
        return f"Baum-Datei nicht geschrieben: {exc}"
    return ""


def main():
    # The outer loop owns Qt for its entire lifetime, including startup from --server.
    app = QApplication.instance() or QApplication(sys.argv)
    transition=None
    while True:
        # A local profile lock is released before entering a server scope.
        # The existing QApplication and Python process survive the mode change.
        with ExitStack() as laufzeit:
            transition=_main(laufzeit,transition)
        if transition is None:return


def _legacy_update_start(root, profiles):
    """Finish the signed compatibility update before permitting normal use."""
    from core import update_legacy_payload as legacy, local_updates
    if legacy.active(root) is None:
        return False
    try:
        work=legacy.prepare_continuation(root,profiles)
    except legacy.RetryRequired as exc:
        if QMessageBox.question(None,"Update vervollstaendigen",str(exc)+"\nErneut versuchen?") != QMessageBox.StandardButton.Yes:
            raise SystemExit(2)
        work=legacy.prepare_continuation(root,profiles,allow_retry=True)
    if work is not None:
        local_updates.launch(work)
        return True
    return False


def _main(laufzeit,transition=None):
    update_marker = os.environ.pop("FELXI_UPDATE_HEALTH", "")
    update_profil = os.environ.pop("FELXI_UPDATE_DATA_DIR", "")
    hauptfenster_test = "--felxi-update-hauptfenster" in sys.argv
    if hauptfenster_test and not update_marker:
        raise SystemExit("Die Hauptfenster-Startprüfung benötigt ein laufendes Update.")
    profil, profilfehler = _argv_wert("--datenprofil")
    if profilfehler:
        raise SystemExit(profilfehler)
    pending = Path(__file__).resolve().parent / ".felxi-update-pending.json"
    if pending.exists():
        state = json.loads(pending.read_text(encoding="utf-8"))
        work = Path(state["work"])
        if not update_marker or Path(update_marker).resolve() != work / "started":
            app = QApplication.instance() or QApplication(sys.argv)
            QMessageBox.critical(None, "Update unterbrochen",
                                 f"Die Installation benötigt eine Wiederherstellung. Sicherung: {work}")
            sys.exit(2)
        # Der Worker schreibt die Start-PID direkt nach Popen. Bis dahin
        # darf der Neustart keine Profildaten öffnen oder migrieren.
        ablauf = time.monotonic() + 10
        while state.get("app_pid") != os.getpid():
            if state.get("app_pid") or time.monotonic() >= ablauf:
                raise RuntimeError("Der Update-Worker hat diesen Neustart nicht bestätigt.")
            time.sleep(0.05)
            state = json.loads(pending.read_text(encoding="utf-8"))
    elif update_marker:
        raise RuntimeError("Zu dieser Update-Startprüfung fehlt der Installationsstatus.")
    from core import startprofil
    # Command-line profile selection applies only to initial startup. An
    # explicit subsequent mode choice is authoritative.
    aktivprofil = update_profil if update_marker else (profil if transition is None else None)
    from core import update_legacy_payload as legacy
    update_root=Path(__file__).resolve().parent
    if legacy.active(update_root) is not None:
        try:
            if update_marker:
                # Validate before the first worker marks its phase healthy;
                # only after its transaction completes may the next worker run.
                import tempfile
                from core.github_updates import VERSION
                with tempfile.TemporaryDirectory(prefix="felxi-legacy-check-") as temp:
                    legacy.validate_bundle(update_root,legacy.active(update_root),Path(temp)/"signed.zip",VERSION)
            else:
                default=str(Path.home()/".beleg_generator")
                chosen=aktivprofil or startprofil.gespeicherter_pfad() or default
                profiles=list(dict.fromkeys([chosen,default]))
                if _legacy_update_start(update_root,profiles): return
        except (OSError,ValueError,RuntimeError) as exc:
            QMessageBox.critical(None,"Update vervollstaendigen",str(exc))
            raise SystemExit(2) from None
    # Isolated command-line profiles, update and layout probes retain the
    # explicitly requested local startup. Server mode branches before SQLite,
    # settings, local startup checks, preloads, authentication and timers.
    try:
        if transition is not None:
            mode,url=transition
            if mode not in ("lokal","server"):raise ValueError("Ungültiger Betriebswechsel.")
            server,force_local=(url,False) if mode=="server" else (None,True)
        else:
            server, force_local = startprofil.server_aus_argv()
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    local_probe = any(a == flag or a.startswith(flag+"=") for a in sys.argv[1:]
                      for flag in ("--layout","--baum"))
    if server and (aktivprofil or update_marker or local_probe):
        raise SystemExit("Serverbetrieb nicht mit lokalen Profil-/Update-/Designprüfungen kombinieren.")
    if not (aktivprofil or update_marker or local_probe or force_local):
        if server or startprofil.betriebsart()=="server":
            return _server_start(server or startprofil.gespeicherter_server())
    from core import storage
    from core.profilsperre import ProfilBelegt, profilsperre
    # Explizite CLI-Profile (z.B. Update/Designer/Tests) überschreiben die
    # lokale Startauswahl, ohne sie zu verändern.
    if not aktivprofil and not update_marker:
        gespeichert = startprofil.gespeicherter_pfad()
        if gespeichert:
            try:
                aktivprofil = startprofil.pruefe_ordner(gespeichert)
            except (OSError, ValueError):
                # Verlorener Datenträger: niemals unbemerkt eine neue
                # Standard-Datenbank öffnen. Auswahl muss bewusst erfolgen.
                auswahl_app = QApplication.instance() or QApplication(sys.argv)
                auswahl_app.setStyle("Fusion")
                auswahl_app.setStyleSheet(build_app_qss())
                QMessageBox.warning(None, "Datenquelle nicht verfügbar",
                                    "Der gespeicherte Datenordner ist nicht verfügbar. Bitte einen anderen Ordner auswählen.")
                from ui.login_datenquelle import LoginDatenquelleDialog
                auswahl = LoginDatenquelleDialog(gespeichert)
                if auswahl.exec() != LoginDatenquelleDialog.Accepted:
                    return
                if auswahl.server_auswahl:
                    try:return startprofil.waehle_betriebsart("server",auswahl.server_auswahl)
                    except (ValueError,OSError) as exc:QMessageBox.warning(None,"Datenquelle",str(exc))
                    return
                if not auswahl.auswahl:return
                aktivprofil = auswahl.auswahl
                try:
                    startprofil.speichere_pfad(aktivprofil)
                except OSError as exc:
                    QMessageBox.warning(None, "Datenquelle", str(exc))
                    return
    profilpfad = aktivprofil or storage.data_dir()
    if not update_marker:
        try:
            laufzeit.enter_context(profilsperre(profilpfad))
        except (ProfilBelegt, OSError) as exc:
            app = QApplication.instance() or QApplication(sys.argv)
            QMessageBox.critical(None, "Datenprofil nicht verfügbar", str(exc))
            sys.exit(2)
    if aktivprofil:
        storage.setze_datenverzeichnis(aktivprofil)
    # Vollstaendige Startdiagnose: getrennte Zeiten vor/nach dem Login,
    # damit die Eingabezeit des Menschen NICHT als Ladezeit erscheint.
    # Nur statische Phasennamen + Millisekunden, niemals Kundendaten.
    from core.perf_diagnostics import PerformanceLog
    start_log = PerformanceLog()
    etappe_start = _PYTHON_ENTRY
    vorm_login_start = _PYTHON_ENTRY

    def _startphase(label):
        nonlocal etappe_start
        jetzt = time.perf_counter()
        start_log.record(label, (jetzt - etappe_start) * 1000)
        etappe_start = jetzt

    _startphase("01 Python-Einstieg und Qt-Imports")
    # Bei einem nativen Qt-/Python-Absturz wird ein Stacktrace gesichert.
    # Das Crashlog blockiert weder Login noch SQLite-Migration.
    from core.diagnose import aktiviere_crashlog
    aktiviere_crashlog()
    from core import fehlerbericht, token_zugriff
    fehlerbericht.install_diagnostics()
    # Windows-Taskleiste: eigenes App-Icon statt Python-Icon
    set_windows_app_id("FelxiSuite.Lite")
    # Vorschau-Layout VOR dem ersten Layout-Zugriff aktivieren.
    layout_pfad, layout_fehler = layout_ersatz_aus_argv()
    if layout_fehler:
        print(layout_fehler, file=sys.stderr)
        sys.exit(2)
    if layout_pfad:
        if not os.path.isfile(layout_pfad):
            print(f"Layout-Datei nicht gefunden: {layout_pfad}",
                  file=sys.stderr)
            sys.exit(2)
        from core import ui_layout
        ui_layout.setze_pfad_ersatz(layout_pfad)
    # Designeraufnahme: Baum nach dem Login schreiben und beenden.
    baum_pfad, baum_fehler = baum_ersatz_aus_argv()
    if baum_fehler:
        print(baum_fehler, file=sys.stderr)
        sys.exit(2)
    # Nummern-Migration geschieht einmal bei BelegApp nach dem Login,
    # nicht bereits während der Anzeige des Anmeldefensters.
    missing = []
    if find_spec("PIL") is None:
        missing.append("pillow (pip install pillow)")
    if find_spec("reportlab") is None:
        missing.append("reportlab (pip install reportlab)")
    if find_spec("openpyxl") is None:
        missing.append("openpyxl (pip install openpyxl)")
    if find_spec("qrcode") is None:
        missing.append("qrcode (pip install qrcode) – ohne dieses Paket kein Girocode-QR")
    if missing:
        print("Hinweis: folgende optionale Pakete fehlen: " + ", ".join(missing),
              file=sys.stderr)

    app = QApplication.instance() or QApplication(sys.argv)
    from ui.combobox_wheel_guard import installiere_combo_wheel_guard
    installiere_combo_wheel_guard(app)
    app.setStyle("Fusion")
    _startphase("02 Crashlog und QApplication")
    from ui.startbildschirm import StartBildschirm, aktiver_startbildschirm
    splash = StartBildschirm()
    from core.github_updates import VERSION
    splash.start("Module werden vorbereitet")
    # Die Migration nutzt bereits einen echten Worker und einen eigenen
    # Fortschrittsdialog. Währenddessen nicht zwei Ladefenster zeigen.
    from core.database import migration_required
    migration_noetig = migration_required()
    _startphase("03 Migrationsbedarf pruefen")
    if migration_noetig:
        splash.stop()
    from ui.startup_progress import vor_login_migrieren
    if not vor_login_migrieren(migration_noetig):
        splash.stop()
        sys.exit(1)
    _startphase("04 Migration und SQLite-Bereitschaft")
    if migration_noetig:
        splash.start("Datenübernahme abgeschlossen")
    splash.phase("Darstellung und Einstellungen werden geladen")
    # Darstellung: aktives Theme (Farben/Verläufe/Transparenz) + moderne
    # Tabellen; ohne Theme gilt die eingebaute Standard-Farbwelt.
    start_theme = time.perf_counter()
    theme = None
    try:
        from settings import load_settings
        s = load_settings(include_secrets=False)
        from core.theme import theme_aus_einstellungen
        theme = theme_aus_einstellungen(s)
        if theme:
            from ui.qss_builder import app_qss_mit_theme
            qss = app_qss_mit_theme(theme)
        else:
            qss = build_app_qss()
    except Exception:
        theme = None
        qss = build_app_qss()
    start_log.record("05a Theme ermitteln und QSS aufbauen",
                     (time.perf_counter() - start_theme) * 1000)
    start_qss = time.perf_counter()
    from ui.qss_builder import theme_anwenden
    theme_anwenden(app, theme, qss=qss)
    app.setWindowIcon(app_icon())   # Icon für alle Fenster/Dialoge
    start_log.record("05b Qt-Stylesheet anwenden und Fenster-Icon",
                     (time.perf_counter() - start_qss) * 1000)
    _startphase("05 Theme und Anwendungsdesign")
    if hauptfenster_test:
        splash.stop()
        _hauptfenster_pruefen(app)
        return
    splash.phase("Anmeldung wird vorbereitet")
    from ui.login_dialog import LoginDialog
    splash.stop()
    _startphase("06 Anmeldungskomponenten vorbereiten")

    # Abmelden (Benutzer-Menü oben rechts) führt zurück zum Login:
    # Bei _logged_out wird die Event-Loop neu gestartet.
    while True:
        fehlerbericht.reset_diagnostics()
        fehlerbericht.record_area("Anmeldung")
        dlg = LoginDialog()
        # Isolierte Designer- und Update-Startprüfungen dürfen ihren
        # vorgesehenen Datenpfad nicht verlassen.
        dlg.b_datenquelle.setEnabled(not (update_marker or layout_pfad or baum_pfad or hauptfenster_test))
        if update_marker:
            from core.local_updates import bestaetige_start
            dlg.setEnabled(False)
            dlg.show()
            app.processEvents()
            bestaetige_start(update_marker, dlg)
            ablauf = time.monotonic() + 10
            while True:
                if time.monotonic() >= ablauf:
                    raise RuntimeError("Update wurde nicht abschließend bestätigt.")
                if not pending.exists():
                    try:
                        laufzeit.enter_context(profilsperre(profilpfad))
                        break
                    except ProfilBelegt:
                        pass
                app.processEvents()
                time.sleep(0.05)
            try:
                if legacy.active(update_root) is not None:
                    dlg.hide()
                    profiles=list(dict.fromkeys([str(profilpfad),str(storage.DEFAULT_DATA_DIR)]))
                    if _legacy_update_start(update_root,profiles): return
            except (OSError,ValueError,RuntimeError) as exc:
                QMessageBox.critical(None,"Update vervollstaendigen",str(exc))
                raise SystemExit(2) from None
            dlg.setEnabled(True)
            dlg.b_datenquelle.setEnabled(not (layout_pfad or baum_pfad or hauptfenster_test))
            update_marker = ""
        _startphase("07 Anmeldedialog aufbauen")
        start_log.record("Vor Login gesamt", (time.perf_counter() - vorm_login_start) * 1000)
        # Keine Log-Datei vor der Anmeldung schreiben: auf langsamen
        # Netzwerkordnern koennte das die sichtbare Startzeit verlaengern.
        # Zeit beim Eingeben von Benutzername/Passwort nicht messen.
        # Bereits waehrend der Benutzer den Dialog sieht, koennen die
        # *Python-Klassendefinitionen* eingelesen werden. Qt-Widgets und
        # Datenzugriffe der BelegApp entstehen weiter erst nach Login im
        # Hauptthread. Keine Secrets/Authentifizierungsdaten im Worker.
        from core.startup_preload import ModulVorbereitung
        modul_vorbereitung = ModulVorbereitung()
        import_timer = QTimer()
        import_timer.setSingleShot(True)
        import_timer.timeout.connect(modul_vorbereitung.starten)
        # Kompatibilitaetsmodus: Bei treiberspezifischen Problemen mit
        # parallelen Imports unter Windows den urspruenglichen Pfad nutzen.
        if os.environ.get('SORTWARE_START_PRELOAD', '1').strip().lower() \
                not in ('0', 'false', 'off', 'no'):
            import_timer.start(250)
        angemeldet = dlg.exec() == LoginDialog.Accepted and bool(dlg.session)
        import_timer.stop()
        if not angemeldet:
            # Auf einen gestarteten Import warten, bevor der Python-Prozess
            # seine Module schliesst (native Qt-Bindings sind beteiligt).
            modul_vorbereitung.warten()
            splash.stop()
            start_log.flush("Startdiagnose ohne Anmeldung")
            if dlg.neue_serverquelle:
                try:
                    return startprofil.waehle_betriebsart("server",dlg.neue_serverquelle)
                except (OSError,ValueError,RuntimeError) as exc:
                    QMessageBox.warning(None,"Datenquelle",f"Serverwechsel fehlgeschlagen: {exc}")
                    etappe_start=vorm_login_start=time.perf_counter()
                    continue
            if dlg.neues_datenprofil:
                try:
                    startprofil.starte_mit_profil(dlg.neues_datenprofil)
                except (OSError, ValueError, RuntimeError) as exc:
                    QMessageBox.warning(None, "Datenquelle", f"Profilwechsel fehlgeschlagen: {exc}")
                    etappe_start = vorm_login_start = time.perf_counter()
                    continue
                return
            sys.exit(0)
        nach_login_start = time.perf_counter()
        etappe_start = nach_login_start
        splash.start("Module werden geladen")
        aktiver_startbildschirm(splash)
        try:
            # Ein laufender Import wird beendet, waehrend der Splash weiter
            # animiert. Bei Preload-Fehlern erfolgt der originale Import im
            # Hauptthread und laesst den richtigen Traceback sichtbar.
            modul_vorbereitung.warten(ereignisse=app.processEvents)
            from app import BelegApp
            start_log.record("08a Importvorbereitung waehrend Login",
                             modul_vorbereitung.dauer_ms)
            _startphase("08 Module und Dienste importieren")
            # Echte Windows-Aufteilung der bisher einzigen 7-s-Importphase.
            # Keine Modulnamen aus Benutzerdaten und kein zusätzliches Laden.
            from app import _import_abschnitte
            for import_titel, import_ms in _import_abschnitte:
                start_log.record(import_titel, import_ms)
            splash.phase("Hauptfenster wird vorbereitet")
            app.processEvents()
            token_zugriff.set_active_session(dlg.session)
            win = BelegApp(session=dlg.session)
            _startphase("09 Module und Hauptfenster vollstaendig aufbauen")
            if layout_pfad:
                # Zweites Fenster für die Designer-Vorschau kennt seinen
                # Titel bereits vor dem ersten Anzeigen.
                win.setWindowTitle(f"{win.windowTitle()} – Layoutvorschau")
            splash.phase("Start abgeschlossen")
            win.show()
            win.setWindowTitle(f"FelxiSuite Lite – {VERSION}")
            _startphase("10 Hauptfenster anzeigen")
            start_log.record("Nach Login gesamt", (time.perf_counter() - nach_login_start) * 1000)
        finally:
            aktiver_startbildschirm(None)
            splash.stop()
            # Auch nach einem Fehler stehen die bis dahin gemessenen
            # Abschnitte im Protokoll, ohne den Start zu blockieren.
            start_log.flush("Startdiagnose vor und nach Anmeldung")
        if baum_pfad:
            # Designeraufnahme: Oberfläche einmal aufnehmen, danach zu.
            # Ohne diese Datei könnte der Designer die bestehende
            # Oberfläche nicht visuell bearbeiten (er importiert die
            # Module der Software bewusst nicht).
            fehler = _baum_aufnehmen(win, baum_pfad, layout_pfad)
            if fehler:
                print(fehler, file=sys.stderr)
                QMessageBox.critical(win, "Baum-Aufnahme", fehler)
            win.close()
            break
        app.exec()          # läuft, bis das Hauptfenster geschlossen wird
        token_zugriff.set_active_session(None)
        if not getattr(win, "_logged_out", False):
            break           # normales Beenden
        win.deleteLater()   # abgemeldet -> zurück zum Login
        # Beim erneuten Login nicht die Nutzungszeit seit dem vorigen
        # Hauptfenster in die Messung des Anmeldedialogs einbeziehen.
        etappe_start = vorm_login_start = time.perf_counter()
    sys.exit(0)


def _server_start(url):
    from services.server_client import server_url
    from core import startprofil
    app=QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    from ui.app_styles import build_server_qss
    from ui.qss_builder import theme_anwenden
    theme_anwenden(app,qss=build_server_qss())
    app.setWindowIcon(app_icon())
    set_windows_app_id("FelxiSuite.Lite")
    try:
        url=server_url(url)
    except ValueError:
        QMessageBox.critical(None,"Serverbetrieb","Die gespeicherte Serveradresse ist ungültig. Mit expliziter --server HTTPS-Adresse oder --lokal neu starten. Es wurde keine lokale Datenbank geöffnet.")
        return
    from ui.server_workspace import ServerWorkspace
    # Same native UI and revision-checked master commands in normal startup.
    # The diagnostic pilot and an explicit read-only safety mode remain opt-in.
    transition=None
    def select_local():
        nonlocal transition
        # Persist only after the previous scope is fully drained.
        transition=("lokal",None)
        # Let the current closeEvent finish before exiting the event loop.
        # Synchronous quit can itself close the last window, leading to a
        # second closeEvent when the original button handler calls close().
        QTimer.singleShot(0, app.quit)
    win=ServerWorkspace(url,local_restart=select_local,
                        shared_ui=("--server-pilot-diagnostic" not in sys.argv),
                        shared_write_preview=("--server-shared-read-only" not in sys.argv))
    win.show()
    app.exec()
    if transition is not None:
        # closeEvent revokes the old server scope and clears all data widgets.
        # Drain jobs before disposing the window and opening the local profile.
        from PySide6.QtCore import QCoreApplication, QEvent, QThreadPool
        from shiboken6 import isValid
        pool = QThreadPool.globalInstance()
        deadline = time.monotonic() + 60
        # A finished worker can have a queued completion that starts a
        # revocation of a stale login token. Deliver those callbacks before
        # destroying their receiver; waitForDone alone does not drain Qt.
        while True:
            app.processEvents()
            if pool.waitForDone(25):
                app.processEvents()
                if not win._jobs and pool.activeThreadCount() == 0:
                    break
            if time.monotonic() >= deadline:
                QMessageBox.warning(None,"Betriebsart","Die bisherigen Serveranfragen sind noch nicht beendet. Der lokale Datenbestand wurde nicht geöffnet.")
                return None
        if isValid(win):
            win.deleteLater()
            QCoreApplication.sendPostedEvents(win, QEvent.DeferredDelete)
        app.processEvents()
        try:
            transition=startprofil.waehle_betriebsart("lokal")
        except (OSError,ValueError,RuntimeError) as exc:
            QMessageBox.warning(None,"Betriebsart",str(exc))
            return None
    return transition


def _hauptfenster_pruefen(app):
    from app import BelegApp
    from shiboken6 import delete

    fenster = BelegApp(startpruefung=True)
    try:
        if fenster.centralWidget() is None or fenster.pdf_service is None:
            raise RuntimeError("Hauptfenster oder Ausgabedienste fehlen.")
        app.processEvents()
    finally:
        delete(fenster)


if __name__ == "__main__":
    if "--sortware-webengine-probe" in sys.argv:
        # Für paketierte macOS-Anwendungen: QtWebEngine isoliert prüfen.
        from ui.webengine_health import main_probe
        raise SystemExit(main_probe())
    main()
