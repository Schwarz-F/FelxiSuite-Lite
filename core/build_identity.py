"""Deterministic diagnostic fingerprint of selected shipped program files only.

This is not a full package signature, machine ID, or proof of loaded bytecode.
No profile, environment variable, Git configuration, credential or local path
is included. The same set of hashes can be calculated from a verified manifest.
"""
from hashlib import sha256
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
CORE_FILES = (
    "app.py", "core/fehlerbericht.py", "core/github_updates.py",
    "core/local_updates.py", "core/release_assets.json", "core/update_paths.py",
    "core/update_retirement.py", "core/update_signatur.py", "core/update_worker.py",
    "server/app.py", "server/db.py", "ui/server_workspace.py",
)
OPTIONAL_FILES = frozenset({"core/update_paths.py"})  # absent in the official older v0.3.3
MAX_BYTES = 4 * 1024 * 1024
_HEX = re.compile(r"[0-9a-f]{64}", re.ASCII)


def from_hashes(hashes):
    """Use only the exact allowlisted entries of an independently verified manifest."""
    if not isinstance(hashes, dict):
        return ""
    marker = sha256(b"FelxiSuite core file fingerprint v1\n")
    for name in CORE_FILES:
        value = hashes.get(name)
        if name in OPTIONAL_FILES and name not in hashes:
            value = "absent"
        elif not isinstance(value, str) or not _HEX.fullmatch(value):
            return ""
        marker.update(name.encode("ascii") + b"\0" + value.encode("ascii") + b"\n")
    return marker.hexdigest()


def installed(root=ROOT):
    """Hash the current on-disk files, fail closed on missing/linked/oversized paths."""
    try:
        root = Path(root).resolve(strict=True)
        hashes = {}
        for name in CORE_FILES:
            path = root / name
            if name in OPTIONAL_FILES and not path.exists() and not path.is_symlink():
                continue
            if path.resolve(strict=True) != path or not path.is_file():
                return ""
            if path.stat().st_size > MAX_BYTES:
                return ""
            with path.open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                return ""
            hashes[name] = sha256(data).hexdigest()
        return from_hashes(hashes)
    except (OSError, RuntimeError, ValueError):
        return ""
