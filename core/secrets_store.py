"""Betriebsgeheimnisse gehören in den OS-Schlüsselbund, nicht in SQLite.

Dienst/Konto sind pro Datenprofil getrennt. Benötigt ``keyring`` und
sein betriebssystemspezifisches Backend (Windows/macOS/Secret Service).
"""
import hashlib
import os
import re
import sys
import threading
import time

from core.storage import data_dir

SECRET_NAMES = ("sumup_api_key", "sumup_affiliate_key", "github_read_token", "github_write_token")
_SERVICE = "FelxiSuite-Lite"
# OS-Schlüsselbund-Zugriffe sind teure IPC/Keychain-Operationen,
# auch unter Windows (Credential Manager). In jeder Sitzung sind viele
# direkte load_settings()-Aufrufe üblich. Deshalb kurz pro Datenprofil
# im RAM zwischenspeichern; set_secret/cache_leeren invalidieren sofort.
# Nichts davon landet in der SQLite-Datenbank oder in Logdateien.
_CACHE_SECONDS = 60.0
_CACHE_LOCK = threading.RLock()
_CACHE = {}


def cache_leeren():
    """Nach Profilwechsel oder expliziter Änderung aufrufen."""
    with _CACHE_LOCK:
        _CACHE.clear()



def _account(name):
    profile = hashlib.sha256(os.path.realpath(data_dir()).encode()).hexdigest()[:20]
    return f"{profile}:{name}"


def _bekannt(name):
    return (name in SECRET_NAMES
            or re.fullmatch(r'(?:reise_imap|github_write|github_issue)_[0-9a-f]{64}', name) is not None
            or re.fullmatch(r'token_scope_(?:github_(?:read|write|issue)_token|sumup_(?:api|affiliate)_key)', name) is not None
            or re.fullmatch(r'token_shared_github_(?:write|issue)_token', name) is not None
            or re.fullmatch(r'token_personal_(?:github_read_token|sumup_(?:api|affiliate)_key)_[0-9a-f]{64}', name) is not None)


def _backend():
    try:
        import keyring
        from keyring.backends.fail import Keyring as FailKeyring
        key = keyring.get_keyring()
        if isinstance(key, FailKeyring) or key.priority <= 0:
            raise RuntimeError("Kein nutzbarer Betriebssystem-Schlüsselbund vorhanden")
        return keyring
    except ImportError as exc:
        raise RuntimeError("Paket 'keyring' fehlt; pip install -r requirements.txt") from exc


def set_secret(name, value):
    if not _bekannt(name):
        raise ValueError("Unbekannter Geheimnisname")
    account = _account(name)
    keyring = _backend()
    if value:
        keyring.set_password(_SERVICE, account, str(value))
    elif keyring.get_password(_SERVICE, account) is not None:
        # Eine verweigerte Löschung darf nicht als Erfolg gemeldet werden.
        keyring.delete_password(_SERVICE, account)
    # Cache erst nach dem erfolgreichen Schreiben invalidieren.
    with _CACHE_LOCK:
        _CACHE.pop(account, None)


def get_secret(name):
    if not _bekannt(name):
        raise ValueError("Unbekannter Geheimnisname")
    env_key = "SORTWARE_" + name.upper()
    if not name.startswith(("github_issue_", "token_")) and os.environ.get(env_key):
        return os.environ[env_key]
    account = _account(name)
    with _CACHE_LOCK:
        entry = _CACHE.get(account)
        if entry is not None and time.monotonic() < entry[0]:
            return entry[1]
    try:
        value = _backend().get_password(_SERVICE, account) or ""
    except RuntimeError:
        return ""
    with _CACHE_LOCK:
        _CACHE[account] = (time.monotonic() + _CACHE_SECONDS, value)
    return value
