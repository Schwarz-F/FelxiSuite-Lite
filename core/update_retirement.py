"""Explicit, signed retirement of unchanged historical program files.

The updater never infers deletion from missing archive members. An explicit
path and one of the known SHA-256 values must match the installed regular file.
Unknown, modified, redirected and profile files remain untouched.
"""
import hashlib
import json
import re
import stat
import unicodedata
from pathlib import Path, PurePosixPath

if __package__:
    from . import update_paths
else:
    import update_paths

CATALOG = "core/retired_program_files.json"
EXECUTABLES = frozenset({
    "tools/start_macos.command",
    "integrations/aerion_engine/sortware-mail-darwin-arm64",
    "integrations/aerion_engine/sortware-mail-darwin-amd64",
    "integrations/aerion_engine/sortware-server-mail-linux-amd64",
    "integrations/aerion_engine/sortware-server-mail-linux-arm64",
})
PROGRAM_ROOTS = frozenset({
    "application", "assets", "bon", "compatibility", "core", "documents",
    "domain", "integrations", "pdfs", "pos", "repositories", "services",
    "tabs", "ui", "wws", "server", "tools", "scripts",
})
PROTECTED = frozenset({"secrets", "private", "backup", "backups", "profiles",
                       "userdata", "data", "uploads", "exports", "logs",
                       "tests", "__pycache__", "dist"})
RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])", re.I)


def _fold(value):
    return unicodedata.normalize("NFC", value).casefold()


def _path(name):
    if not isinstance(name, str) or not name or len(name) > 1024:
        raise ValueError("Ungültiger Löschpfad")
    p = PurePosixPath(name)
    if (p.is_absolute() or p.as_posix() != name or unicodedata.normalize("NFC", name) != name or len(p.parts) < 2
            or p.parts[0] not in PROGRAM_ROOTS
            or name == CATALOG or name.startswith("core/release_payload/")
            or any(part in (".", "..") or part.startswith(".")
                   or part.casefold() in PROTECTED or part.endswith((".", " "))
                   or RESERVED.fullmatch(part.split(".", 1)[0].rstrip())
                   or any(ord(c) < 32 or c in '<>:"\\|?*' for c in part)
                   for part in p.parts)):
        raise ValueError("Unzulässiger Löschpfad: " + name)
    # User-editable data types are never retired by the executable updater.
    if p.suffix.lower() not in {".py", ".js", ".css", ".html", ".png", ".svg", ".ico",
                               ".xml", ".qss", ".go", ".sql", ".md", ".txt",
                               ".ttf", ".otf", ".woff", ".woff2", ".jpg",
                               ".jpeg", ".gif", ".webp", ".exe", ".dll", ".so",
                               ".dylib", ".command", ".bat", ".ps1"} and name not in EXECUTABLES and not update_paths.executable(name):
        raise ValueError("Nicht löschbarer Programmdateityp: " + name)
    return p


def validate(retired, files, *, allowed=None):
    if not isinstance(retired, dict) or len(retired) > 16000:
        raise ValueError("Ungültige signierte Löschliste")
    installed = {_fold(name) for name in files}
    seen = set()
    for name, hashes in retired.items():
        path = _path(name)
        key = _fold(name)
        if (key in seen or key in installed
                or any(key.startswith(other + "/") or other.startswith(key + "/")
                       for other in installed)
                or allowed is not None and not allowed(path)):
            raise ValueError("Löschpfad kollidiert mit einer Programmdatei: " + name)
        seen.add(key)
        if (not isinstance(hashes, list) or not hashes or len(hashes) > 128
                or any(not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value)
                       for value in hashes) or len(set(hashes)) != len(hashes)):
            raise ValueError("Ungültige Altdatei-Prüfsumme: " + name)
    return retired


def catalog(root, files, *, allowed=None):
    root = Path(root)
    path = root / CATALOG
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    validate(raw, {}, allowed=allowed)
    installed = {_fold(name) for name in files}
    active = {name: hashes for name, hashes in raw.items()
              if _fold(name) not in installed and not (root/name).exists()
              and not (root/name).is_symlink()}
    return validate(active, files, allowed=allowed)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def candidate(root, name, profiles):
    """Return only a regular, nonredirected, program-owned file outside profiles."""
    path = root / _path(name)
    try:
        if path.resolve() != path:
            return None
        # macOS/Windows volumes may be case-insensitive and normalize Unicode
        # differently. A conservative normalized-prefix check protects profiles
        # even when the spelling differs; samefile also covers aliases.
        path_parts = tuple(_fold(x) for x in path.parts)
        for profile in profiles:
            other = Path(profile).resolve()
            other_parts = tuple(_fold(x) for x in other.parts)
            if path_parts[:len(other_parts)] == other_parts:
                return None
            if other.exists() and any(parent.exists() and parent.samefile(other)
                                      for parent in (path, *path.parents)):
                return None
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
    except (OSError, RuntimeError):
        return None
    return path


def select(root, retired, profiles, report=lambda *args: None):
    result = {}
    for name, hashes in retired.items():
        path = candidate(root, name, profiles)
        if path is not None:
            current = digest(path)
            if current in hashes:
                result[name] = current
                continue
        if (root / name).exists() or (root / name).is_symlink():
            report("Abweichende Altdatei beibehalten", 0, 0, name)
    return result
