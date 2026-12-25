"""Lokale Start-Datenquelle, unabhängig von der ausgewählten SQLite-Datenbank."""

from pathlib import Path
import os
import subprocess
import sys

from PySide6.QtCore import QSettings

_KEY = "datenverzeichnis"
_SERVER_KEY = "server_url"
_MODE_KEY = "betriebsart"


def _settings():
    # Nicht im Datenprofil speichern: die Auswahl ist vor dessen Öffnung nötig.
    return QSettings("FelxiSuite", "Startprofil")


def gespeicherter_pfad(settings=None):
    s = _settings() if settings is None else settings
    return str(s.value(_KEY, "") or "")


def speichere_pfad(pfad, settings=None):
    s = _settings() if settings is None else settings
    if pfad:
        s.setValue(_KEY, str(pfad))
    else:
        s.remove(_KEY)
    s.sync()
    if s.status() != QSettings.Status.NoError:
        raise OSError("Die lokale Start-Datenquelle konnte nicht gespeichert werden.")


def gespeicherter_server(settings=None):
    s = _settings() if settings is None else settings
    return str(s.value(_SERVER_KEY, "") or "")


def betriebsart(settings=None):
    s = _settings() if settings is None else settings
    return str(s.value(_MODE_KEY, "lokal") or "lokal")


def _speichere_betriebsart(mode, url=None, settings=None):
    s = _settings() if settings is None else settings
    if mode not in ("lokal", "server"):
        raise ValueError("Unbekannte Betriebsart.")
    if url is not None:
        from services.server_client import server_url
        s.setValue(_SERVER_KEY, server_url(url))
    s.setValue(_MODE_KEY, mode)
    s.sync()
    if s.status() != QSettings.Status.NoError:
        raise OSError("Die Start-Datenquelle konnte nicht gespeichert werden.")


def server_aus_argv(argv=None):
    args=list(sys.argv[1:] if argv is None else argv)
    index=0; result=None; local=False
    while index<len(args):
        arg=args[index]
        if arg=="--lokal":
            local=True
        elif arg=="--server":
            from services.server_client import server_url
            index+=1
            if index>=len(args) or args[index].startswith("--"):
                raise ValueError("--server benötigt eine Server-URL.")
            result=server_url(args[index])
        elif arg.startswith("--server="):
            from services.server_client import server_url
            result=server_url(arg.split("=",1)[1])
        index+=1
    if local and result:
        raise ValueError("Server- und lokaler Modus schließen sich aus.")
    return result, local


def _start(source, *, settings=None, popen=None):
    s=_settings() if settings is None else settings
    old_mode=betriebsart(s); old_url=gespeicherter_server(s)
    mode,url=source
    _speichere_betriebsart(mode,url,settings=s)
    try:
        args=neustart_argumente(None)
        args += ["--server",url] if mode=="server" else ["--lokal"]
        flags={"creationflags":getattr(subprocess,"CREATE_NO_WINDOW",0)} if os.name=="nt" else {}
        (popen or subprocess.Popen)(args,cwd=str(Path(__file__).resolve().parents[1]),**flags)
    except Exception:
        s.setValue(_MODE_KEY,old_mode)
        if old_url:s.setValue(_SERVER_KEY,old_url)
        else:s.remove(_SERVER_KEY)
        s.sync()
        raise


def waehle_betriebsart(mode, url=None, *, settings=None):
    """Only persist an explicitly chosen mode. No subprocess or local DB access."""
    if mode=="server":
        from services.server_client import server_url
        url=server_url(url)
    elif mode!="lokal" or url is not None:
        raise ValueError("Ungültige Betriebsart.")
    _speichere_betriebsart(mode,url,settings=settings)
    return mode,url


def starte_mit_server(url, *, settings=None, popen=None):
    from services.server_client import server_url
    url=server_url(url)
    _start(("server",url),settings=settings,popen=popen)
    return url


def starte_lokal(*,settings=None,popen=None):
    _start(("lokal",None),settings=settings,popen=popen)


def pruefe_ordner(pfad):
    """Nur bestehende, beschreibbare Ordner oder erkannte Profile zulassen."""
    if not str(pfad or "").strip():
        raise ValueError("Bitte einen Datenordner auswählen.")
    ziel = Path(str(pfad).strip()).expanduser()
    if not ziel.is_absolute():
        raise ValueError("Bitte einen absoluten Datenpfad angeben.")
    ziel = ziel.resolve(strict=True)
    if not ziel.is_dir() or not os.access(ziel, os.R_OK | os.W_OK):
        raise ValueError("Der Datenordner ist nicht verfügbar oder nicht beschreibbar.")
    return str(ziel)


def neues_profil(pfad):
    """Schutz vor versehentlicher Migration eines beliebigen alten Ordners."""
    ziel = Path(pruefe_ordner(pfad))
    from core import storage
    bekannte = {"sortware.sqlite3", "ADMIN_ERSTEINRICHTUNG.txt"}
    # Legacy-Profile mit bekannten Dateien bleiben auswählbar.
    bekannte.update(Path(fn()).name for fn in storage._PFADE.values()
                    if str(fn()).lower().endswith(".json"))
    if any((ziel / name).is_file() for name in bekannte):
        return False
    if any(p.name != ".felxi-profil.lock" for p in ziel.iterdir()):
        raise ValueError("Der Ordner enthält kein erkanntes Sortware-Profil und ist nicht leer. Bitte einen leeren Ordner für ein neues Profil auswählen.")
    return True


def neustart_argumente(pfad, argv=None, executable=None, frozen=None):
    argv = list(sys.argv if argv is None else argv)
    executable = executable or sys.executable
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    args = []
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg in ("--datenprofil", "--server"):
            i += 2
            continue
        if arg != "--lokal" and not arg.startswith(("--datenprofil=", "--server=")):
            args.append(arg)
        i += 1
    start = [executable] if frozen else [executable, str(Path(__file__).resolve().parents[1] / "main.py")]
    return start + args + (["--datenprofil", str(pfad)] if pfad else [])


def starte_mit_profil(pfad, *, settings=None, popen=None):
    """Neuer Prozess, damit kein Auth-/DB-/Importcache des alten Profils lebt."""
    ziel = pruefe_ordner(pfad)
    neues_profil(ziel)
    from core.profilsperre import profilsperre
    # Verfügbarkeit des Zielprofils prüfen, ohne die SQLite-Datei zu öffnen.
    with profilsperre(ziel):
        pass
    alt = gespeicherter_pfad(settings)
    speichere_pfad(ziel, settings)
    old_mode = betriebsart(settings)
    _speichere_betriebsart("lokal", settings=settings)
    starten = subprocess.Popen if popen is None else popen
    try:
        flags = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
        starten(neustart_argumente(ziel), cwd=str(Path(__file__).resolve().parents[1]), **flags)
    except Exception:
        speichere_pfad(alt, settings)
        _speichere_betriebsart(old_mode, settings=settings)
        raise
    return ziel
