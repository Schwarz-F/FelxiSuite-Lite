"""Stable consumer installation boundary, independent of publisher asset discovery.

This module also runs standalone from the trusted pre-update worker snapshot.
An authenticated manifest is required by both callers before invoking validate.
"""
import hashlib
import json
import re
import unicodedata
from pathlib import Path, PurePosixPath

ASSET_CATALOG = "core/release_assets.json"
RETIRE_CATALOG = "core/retired_program_files.json"
ROOTS = frozenset("application assets bon compatibility core documents domain integrations pdfs pos repositories services tabs ui wws server tools scripts".split())
PROTECTED = frozenset("secrets secret private backup backups profiles profile userdata user_data data uploads exports logs tests __pycache__ dist cache credentials configuration userprofiles".split())
ASSET_SUFFIXES = frozenset(".png .ico .svg .jpg .jpeg .json .html .css .js .ttf .otf .docx .md .txt .sql .qss .xml .pdf .woff .woff2 .gif .webp .yaml .yml".split())
GENERATED = frozenset({"README.md","requirements.txt","requirements-browser.txt","core/release_payload/README.md","core/release_payload/requirements-browser.txt", ASSET_CATALOG})
DOCKER = frozenset({"server/Dockerfile","server/.dockerignore","server/Dockerfile.dockerignore"})
RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])", re.I)
ENGINE_BINARY = re.compile(r"sortware-[a-z0-9][a-z0-9-]*-(?:linux|darwin|windows)-(?:amd64|arm64|386|arm|riscv64)(?:\.exe)?|sortware-[a-z0-9][a-z0-9-]*\.exe")
SAFE_SCRIPT = frozenset({".ps1",".bat",".command",".sh"})
PLATFORM = re.compile(r"(linux|darwin|windows)-(amd64|arm64|386|arm|riscv64)")
TOOL_NAME = re.compile(r"sortware-[a-z0-9][a-z0-9-]*")


def _platform_binary(p):
    # Future native binaries have one portable namespace, not arbitrary
    # extensions anywhere in the application tree.
    if p.parts[:2] == ("tools","bin") and len(p.parts) == 4:
        platform, name = p.parts[2:]
    elif len(p.parts) == 5 and p.parts[0] == "integrations" and p.parts[2] == "bin":
        platform, name = p.parts[3:]
    else:
        return False
    match = PLATFORM.fullmatch(platform)
    if not match:
        return False
    if match[1] == "windows":
        return name.endswith(".exe") and TOOL_NAME.fullmatch(name[:-4]) is not None
    return TOOL_NAME.fullmatch(name) is not None


def fold(name):
    return unicodedata.normalize("NFC", name).casefold()


def path(name):
    if not isinstance(name, str) or not name or len(name) > 1024:
        raise ValueError("Unzulässiger Updatepfad")
    p = PurePosixPath(name)
    if (p.is_absolute() or p.as_posix() != name or unicodedata.normalize("NFC", name) != name
            or not p.parts or any(
                part in (".","..") or len(part) > 255 or
                (part.startswith(".") and name != "server/.dockerignore")
                or part.casefold() in PROTECTED or part.endswith((".", " "))
                or RESERVED.fullmatch(part.split(".",1)[0].rstrip())
                or any(ord(c) < 32 or ord(c) == 127 or c in '<>:"\\|?*' for c in part)
                for part in p.parts)):
        raise ValueError("Unzulässiger Updatepfad: " + name)
    # Never install runtime settings, credentials or profile-like assets even
    # when somebody accidentally includes them in the signed approval catalog.
    if p.suffix.lower() in {".json",".yaml",".yml",".txt",".xml"} and re.search(
            r"(?:^|[_.-])(?:secrets?|credentials?|passwords?|tokens?|private[-_]key|profiles?|userdata|customers|kunden|settings)(?:[_.-]|$)",
            p.name, re.I):
        raise ValueError("Geschützter Updatepfad: " + name)
    return p


def executable(name):
    p = PurePosixPath(name)
    if len(p.parts) >= 2 and p.parts[0] in {"tools","scripts"} and p.suffix in {".command",".sh"}:
        return True
    if _platform_binary(p):
        return not p.name.endswith(".exe")
    return (p.parts[:2] == ("integrations","aerion_engine") and len(p.parts) == 3
            and ENGINE_BINARY.fullmatch(p.name) is not None and not p.name.endswith(".exe"))


def category(name):
    p = path(name)
    suffix = p.suffix.lower()
    if name in GENERATED:
        return "generated"
    if suffix == ".py" and (len(p.parts) == 1 or p.parts[0] in ROOTS):
        return "code"
    if len(p.parts) < 2 or p.parts[0] not in ROOTS:
        raise ValueError("Unzulässiger Updatepfad: " + name)
    if _platform_binary(p):
        return "asset"
    if name in DOCKER or (p.parts[:2] == ("integrations","aerion_engine")
       and (suffix == ".go" or (len(p.parts) == 3 and
            (p.name in {"LICENSE","go.mod","go.sum"} or ENGINE_BINARY.fullmatch(p.name))))):
        return "asset"
    if p.parts[0] in {"tools","scripts"} and suffix in SAFE_SCRIPT:
        return "asset"
    if suffix in ASSET_SUFFIXES:
        return "asset"
    raise ValueError("Unzulässiger Updatepfad: " + name)


def allowed(p):
    try:
        category(p.as_posix())
        return True
    except ValueError:
        return False


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Doppelter Katalogschlüssel")
        result[key] = value
    return result


def _catalog(files, name, read):
    if name not in files:
        return {}
    raw = read(name)
    if len(raw) > 2 * 1024 * 1024 or hashlib.sha256(raw).hexdigest() != files[name]:
        raise ValueError("Katalog-Prüfsumme ungültig: " + name)
    result = json.loads(raw, object_pairs_hook=_pairs)
    if not isinstance(result, dict):
        raise ValueError("Ungültiger Updatekatalog: " + name)
    return result


def validate(manifest, read):
    files = manifest.get("files")
    if manifest.get("product") != "FelxiSuite-Lite" or not isinstance(files, dict) or not files:
        raise ValueError("Ungültige signierte Dateiliste")
    kinds = {}
    seen = set()
    for name, digest in files.items():
        kinds[name] = category(name)
        key = fold(name)
        if key in seen:
            raise ValueError("Kollidierende Updatepfade")
        seen.add(key)
        if not isinstance(digest,str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Ungültige SHA-256-Angabe im Manifest")
    for key in seen:
        if any("/".join(key.split("/")[:i]) in seen for i in range(1,len(key.split("/")))):
            raise ValueError("Kollidierende Updatepfade")
    # Manifest already authenticates each hash. The equally authenticated
    # release asset catalog is a second, publisher-maintained ownership check.
    catalog = _catalog(files, ASSET_CATALOG, read)
    for name, kind in kinds.items():
        if kind == "asset" and catalog.get(name) != files[name]:
            raise ValueError("Datei fehlt im freigegebenen Updatekatalog: " + name)
    retired = manifest.get("retired", {})
    if retired:
        historical = _catalog(files, RETIRE_CATALOG, read)
        if any(historical.get(name) != hashes for name, hashes in retired.items()):
            raise ValueError("Löschliste stimmt nicht mit Altdatei-Katalog überein")


def protect_destination(root, name, profiles):
    """Reject file targets in configured user profiles, including aliases."""
    destination = root / path(name)
    target_parts = tuple(fold(x) for x in destination.parts)
    for value in profiles:
        profile = Path(value).resolve()
        profile_parts = tuple(fold(x) for x in profile.parts)
        if target_parts[:len(profile_parts)] == profile_parts:
            raise ValueError("Updatepfad liegt in einem Datenprofil: " + name)
        if profile.exists() and any(parent.exists() and parent.samefile(profile)
                                    for parent in (destination,*destination.parents)):
            raise ValueError("Updatepfad liegt in einem Datenprofil: " + name)
