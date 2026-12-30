"""Signed transition for the exact five server assets rejected by the 0.3.2 updater.

The first, ordinary signed update installs only paths known to that consumer.
The new consumer independently verifies a signed second-stage archive, then
uses its normal update worker (including backup, protected paths and rollback).
No code or binary is executed out of the compatibility resource itself.
"""
import base64
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time
import zipfile

BUNDLE = "core/release_payload/legacy-server-assets.json"
CATALOG = "core/release_assets.json"
PATHS = frozenset({
    "integrations/aerion_engine/sortware-server-mail-linux-amd64",
    "integrations/aerion_engine/sortware-server-mail-linux-arm64",
    "integrations/aerion_engine/sortware-server-mail.exe",
    "server/Dockerfile.dockerignore",
    "tools/build_server_mail_engine.py",
})
MAX_BUNDLE = 100 * 1024 * 1024


class RetryRequired(RuntimeError):
    pass


def make_bundle(version, contents, catalog, key):
    from core import update_paths, update_signatur
    if set(contents) != PATHS or key is None:
        raise ValueError("Unvollstaendige signierte 0.3.2-Updatekomponenten")
    all_files = {**contents, CATALOG: catalog}
    files = {name: hashlib.sha256(data).hexdigest() for name, data in all_files.items()}
    manifest = update_signatur.manifest_signieren(dict(product="FelxiSuite-Lite",
        version=version, minimum_version="0.2.9", files=files, notes=""), key)
    update_paths.validate(manifest, all_files.__getitem__)
    mem = io.BytesIO()
    with zipfile.ZipFile(mem, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in sorted(all_files.items()):
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = (0o100755 if update_paths.executable(name) else 0o100644) << 16
            z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("felxisuite-update.json", json.dumps(manifest))
    result = json.dumps({"archive": base64.b64encode(mem.getvalue()).decode("ascii")},
                        separators=(",", ":")).encode("ascii")
    if len(result) > MAX_BUNDLE:
        raise ValueError("0.3.2-Kompatibilitaetspaket zu gross")
    return result


def active(root):
    """An outer manifest authenticates the catalogue; the inner archive is independently signed."""
    from core import update_sicherung as safe
    root = Path(root).resolve()
    catalog = safe.sichere_datei(root, CATALOG)
    if not catalog.is_file():
        return None
    if catalog.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("Updatekatalog zu gross")
    data = json.loads(catalog.read_bytes())
    if not isinstance(data, dict):
        raise ValueError("Ungueltiger Updatekatalog")
    return data.get(BUNDLE)


def validate_bundle(root, expected, target, version):
    from core import local_updates as local, update_sicherung as safe
    from core.github_updates import version as parse_version
    root = Path(root).resolve()
    file = safe.sichere_datei(root, BUNDLE)
    if not file.is_file() or file.stat().st_size > MAX_BUNDLE:
        raise ValueError("Signiertes 0.3.2-Kompatibilitaetspaket fehlt oder ist zu gross")
    raw = file.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Kompatibilitaetspaket wurde veraendert")
    value = json.loads(raw, object_pairs_hook=local._json_objekt)
    if not isinstance(value, dict) or set(value) != {"archive"} or not isinstance(value["archive"], str):
        raise ValueError("Ungueltiges Kompatibilitaetspaket")
    target.write_bytes(base64.b64decode(value["archive"], validate=True))
    # Deliberately only for the signed, exact same-version continuation. The
    # normal update entry points retain the strict greater-version requirement.
    a,b,c,_,_=parse_version(version)
    if version != f"{a}.{b}.{c}":
        raise ValueError("Kompatibilitaetspaket benoetigt eine stabile Version")
    basis=f"{a}.{b}.{c}-rc.1"
    manifest=local.inspect(target,basisversion=basis)
    if manifest["version"] != version or set(manifest["files"]) != PATHS | {CATALOG} or manifest.get("retired"):
        raise ValueError("Kompatibilitaetspaket hat unerwartete Pfade oder Version")
    with zipfile.ZipFile(target) as z:
        catalogue=json.loads(z.read(CATALOG),object_pairs_hook=local._json_objekt)
        if BUNDLE in catalogue:
            raise ValueError("Kompatibilitaetspaket darf sich nicht erneut aktivieren")
    return manifest,basis


def prepare_continuation(root, profiles, *, allow_retry=False, timeout=15):
    from core import github_updates as gh, local_updates as local, update_sicherung as safe, update_paths
    from core.update_worker import installationssperre
    root=Path(root).resolve()
    expected=active(root)
    if expected is None:
        return None
    # The first update's worker must have released its transaction before a
    # second worker may be prepared. No writes from an overlapping update.
    safe.sichere_datei(root,".felxi-update.lock")
    deadline=time.monotonic()+timeout
    while True:
        try:
            with installationssperre(root):
                if (root/".felxi-update-pending.json").exists():
                    raise RuntimeError("Erste Updateinstallation noch nicht abgeschlossen")
                break
        except RuntimeError:
            if time.monotonic()>=deadline:
                raise
            time.sleep(.1)
    for name in PATHS | {CATALOG,BUNDLE}:
        update_paths.protect_destination(root,name,profiles)
        safe.sichere_datei(root,name)
    marker=safe.sichere_datei(root,".felxi-updates/legacy-server-continuation.json")
    if marker.is_file() and not allow_retry:
        if json.loads(marker.read_bytes()).get("sha256") == expected:
            raise RetryRequired("Die Kompatibilitaetsinstallation ist noch nicht abgeschlossen.")
    with tempfile.TemporaryDirectory(prefix="felxi-legacy-stage-") as temp:
        archive=Path(temp)/"signed.zip"
        manifest,basis=validate_bundle(root,expected,archive,gh.VERSION)
        work=local.prepare(archive,erwartet=manifest,installationsordner=root,
                           basisversion=basis,datenprofile=profiles)
        safe.atomar_schreiben(marker,json.dumps({"sha256":expected}).encode("ascii"))
        return work
