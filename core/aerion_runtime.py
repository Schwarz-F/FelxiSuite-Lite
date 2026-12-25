"""Platform selection for the bundled Aerion pipe transport; no account access."""
from __future__ import annotations

import os
import platform
import stat
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = "3132e0a3d6a56676440e35710e8eae9f42b67fff"
CPU_TYPES = {"amd64": 0x01000007, "arm64": 0x0100000C}


def mac_arch(machine=None):
    value = (machine or platform.machine()).lower()
    if value in ("arm64", "aarch64"):
        return "arm64"
    if value in ("x86_64", "amd64", "x64"):
        return "amd64"
    raise ValueError(f"Nicht unterstützte macOS-Architektur: {value}")


def binary_name(system=None, machine=None):
    system = system or sys.platform
    if system == "win32":
        return "sortware-mail.exe"
    if system == "darwin":
        return "sortware-mail-darwin-" + mac_arch(machine)
    return "sortware-mail"


def macho_matches(path, arch):
    """Only accept thin little-endian 64-bit Mach-O executables for the target."""
    if Path(path).is_symlink():
        return False
    try:
        with Path(path).open("rb") as stream:
            header = stream.read(16)
        magic, cpu, subtype, filetype = struct.unpack("<IIII", header)
        return magic == 0xFEEDFACF and cpu == CPU_TYPES[arch] and filetype == 2
    except (OSError, struct.error, KeyError):
        return False


def executable(root=ROOT, system=None, machine=None):
    system = system or sys.platform
    folder = Path(root) / "integrations" / "aerion_engine"
    target = folder / binary_name(system, machine)
    if system == "darwin" and not target.exists():
        # A previous locally compiled native binary is usable only if its
        # actual machine type matches; never try a Windows or foreign binary.
        old = folder / "sortware-mail"
        if macho_matches(old, mac_arch(machine)):
            return old
    return target


def prepare_macos(path, machine=None):
    """ZIP extraction may lose Unix execute bits; restore only the owner bit."""
    path = Path(path)
    if not macho_matches(path, mac_arch(machine)):
        raise OSError("Aerion-Build fehlt oder passt nicht zur Mac-Architektur.")
    mode = stat.S_IMODE(path.stat().st_mode)
    if not mode & stat.S_IXUSR:
        path.chmod(mode | stat.S_IXUSR)
    if not os.access(path, os.X_OK):
        raise OSError("Aerion-Build ist nicht ausführbar.")
    return path
