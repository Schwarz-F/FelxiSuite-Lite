"""Prüft signierte Updates und installiert sie mit dem aktuellen Update-Worker.

Für ältere Installationen ist dieses Werkzeug der Einstieg über eine getrennt
bezogene, vertrauenswürdige Werkzeugkopie. Der öffentliche Prüfschlüssel ist in einer vertrauenswürdigen Werkzeugkopie
vorhanden; alternativ kann er getrennt bereitgestellt werden. Kein Schlüssel
aus dem gerade zu prüfenden Update wird als Vertrauensanker akzeptiert.
"""

import argparse
import ast
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import local_updates, update_worker


def installierte_version(root):
    p = root / "core" / "github_updates.py"
    for anweisung in ast.parse(p.read_bytes(), filename=str(p)).body:
        if isinstance(anweisung, ast.Assign) and any(
            isinstance(ziel, ast.Name) and ziel.id == "VERSION" for ziel in anweisung.targets
        ):
            version = ast.literal_eval(anweisung.value)
            if isinstance(version, str):
                return version
    raise ValueError(f"Installierte Version konnte nicht ermittelt werden: {p}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paket", type=Path)
    parser.add_argument("--installation", type=Path, required=True)
    parser.add_argument("--datenprofil", type=Path, action="append", default=[],
                        help="Aktives Profil zuerst. Weitere Datenwurzeln können folgen.")
    parser.add_argument("--app-pid", type=int, default=0,
                        help="PID eines laufenden Altprozesses. Ohne PID muss die Anwendung geschlossen sein.")
    parser.add_argument("--installieren", action="store_true")
    args = parser.parse_args()
    version = installierte_version(args.installation)
    manifest = local_updates.inspect(args.paket, basisversion=version)
    print(f"Signatur und Datei-Hashes gültig. {version} → {manifest['version']}", flush=True)
    if not args.installieren:
        return
    if not args.datenprofil:
        parser.error("--installieren benötigt mindestens ein --datenprofil.")
    work = local_updates.prepare(
        args.paket, erwartet=manifest, installationsordner=args.installation,
        basisversion=version, datenprofile=args.datenprofil, programm_pid=args.app_pid,
    )
    print(f"Arbeitsordner für Installation und Wiederherstellung: {work}", flush=True)
    erledigt = update_worker.main(
        work, lambda phase, aktuell, gesamt, name: print(phase, aktuell, gesamt, flush=True)
        if aktuell == gesamt else None,
    )
    if not erledigt:
        print(f"Die Installation ist bestätigt. Nachbereitung im Arbeitsordner: {work}", flush=True)
        return
    try:
        shutil.rmtree(work)
    except OSError as exc:
        print(f"Die Installation ist bestätigt. Arbeitsordner konnte nicht entfernt werden: {exc}",
              file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
