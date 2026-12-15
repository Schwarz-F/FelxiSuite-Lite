"""Gezielte Fehlerprotokollierung für Dokumenterstellung und Vorlagen."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def dokument_logger():
    logger = logging.getLogger("sortware.dokumenterstellung")
    from core.storage import data_dir
    logfile = Path(data_dir()) / "logs" / "dokument_erstellung.log"
    # Beim Profilwechsel wird das Log in den neuen Datenordner verlegt.
    if not any(isinstance(h, RotatingFileHandler) and
               Path(h.baseFilename) == logfile for h in logger.handlers):
        for h in list(logger.handlers):
            if isinstance(h, RotatingFileHandler):
                logger.removeHandler(h)
                h.close()
        logfile.parent.mkdir(parents=True, exist_ok=True)
        h = RotatingFileHandler(logfile, maxBytes=1_000_000,
                                backupCount=3, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(h)
    logger.setLevel(logging.ERROR)
    return logger

_CRASH_LOG_HANDLE = None


def aktiviere_crashlog():
    """Schreibt auch Python-Fatal-/C-Erweiterungsabstürze in eine Logdatei.

    Fehler beim Einrichten dürfen den Programmstart nicht verhindern.
    """
    global _CRASH_LOG_HANDLE
    try:
        import faulthandler
        from core.storage import data_dir
        log = Path(data_dir()) / "logs" / "crash.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        if _CRASH_LOG_HANDLE is not None:
            return str(log)
        handle = log.open("a", encoding="utf-8", buffering=1)
        faulthandler.enable(file=handle, all_threads=True)
        _CRASH_LOG_HANDLE = handle  # offener Handle ist zwingend notwendig
        return str(log)
    except (OSError, RuntimeError, ValueError):
        return None
