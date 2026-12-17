"""Gemeinsame Profilzugriffe und exklusiver Zugriff bei Updates."""

from contextlib import contextmanager
import os
from pathlib import Path


DATEINAME = ".felxi-profil.lock"


class ProfilBelegt(RuntimeError):
    pass


@contextmanager
def profilsperre(profil, *, exklusiv=False):
    pfad = Path(profil).resolve()
    pfad.mkdir(parents=True, exist_ok=True)
    with (pfad / DATEINAME).open("a+b") as sperre:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            import msvcrt

            class Overlapped(ctypes.Structure):
                _fields_ = [
                    ("internal", ctypes.c_size_t), ("internal_high", ctypes.c_size_t),
                    ("offset", wintypes.DWORD), ("offset_high", wintypes.DWORD),
                    ("event", wintypes.HANDLE),
                ]

            lock = ctypes.WinDLL("kernel32", use_last_error=True).LockFileEx
            lock.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                             wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(Overlapped)]
            lock.restype = wintypes.BOOL
            offset = Overlapped()
            flags = 1 | (2 if exklusiv else 0)
            if not lock(msvcrt.get_osfhandle(sperre.fileno()), flags, 0, 1, 0, ctypes.byref(offset)):
                fehler = ctypes.get_last_error()
                if fehler == 33:  # ERROR_LOCK_VIOLATION
                    raise ProfilBelegt(f"Das Datenprofil wird gerade verwendet: {pfad}")
                raise ctypes.WinError(fehler)
        else:
            import fcntl
            try:
                modus = fcntl.LOCK_EX if exklusiv else fcntl.LOCK_SH
                fcntl.flock(sperre.fileno(), modus | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ProfilBelegt(f"Das Datenprofil wird gerade verwendet: {pfad}") from exc
        # Das Betriebssystem gibt die Sperre auch bei Prozessabbruch frei.
        yield
