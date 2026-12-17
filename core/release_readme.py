"""Verwaltete Release-Metadaten für die öffentliche README."""

from pathlib import Path

START = "<!-- felxisuite:version:start -->"
ENDE = "<!-- felxisuite:version:end -->"


def render(text, version):
    if (text.count(START), text.count(ENDE)) != (1, 1):
        raise ValueError("README benötigt genau einen verwalteten Versionsabschnitt")
    vorher, rest = text.split(START, 1)
    if ENDE not in rest:
        raise ValueError("Versionsabschnitt in der README ist ungültig")
    _, nachher = rest.split(ENDE, 1)
    vorab = "-" in version
    status = "Vorabversion" if vorab else "Stabile Version"
    badge_version = version.replace("-", "--")
    badge_farbe = "orange" if vorab else "green"
    block = (f"{START}\n"
             f"![Version {version}](https://img.shields.io/badge/FelxiSuite_Lite-{badge_version}-{badge_farbe})\n\n"
             f"**Version:** {version} · {status}\n"
             f"{ENDE}")
    return vorher + block + nachher


def refresh(root, version):
    path = Path(root) / "README.md"
    vorher = path.read_text(encoding="utf-8")
    nachher = render(vorher, version)
    if nachher != vorher:
        path.write_text(nachher, encoding="utf-8")


def installiere_patch_dokumentation(root, dateien, version):
    """Übernimmt die vom Altinstaller akzeptierten Dokumentationspfade."""
    import os
    import tempfile
    from core.github_updates import PATCH_DOKUMENTATION

    root = Path(root)
    for name, paketpfad in PATCH_DOKUMENTATION.items():
        if paketpfad not in dateien:
            continue
        ziel = root / name
        if ziel.is_symlink():
            continue
        inhalt = (root / paketpfad).read_text(encoding="utf-8")
        if ziel.exists():
            if name != "README.md":
                continue
            vorhanden = ziel.read_text(encoding="utf-8")
            if START in vorhanden:
                inhalt = render(vorhanden, version)
            elif vorhanden.strip() != "# FelxiSuite-Lite":
                continue
        with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=root, prefix=".felxi-doc-", delete=False
        ) as temp:
            quelle = Path(temp.name)
            try:
                temp.write(inhalt)
            except BaseException:
                temp.close()
                quelle.unlink(missing_ok=True)
                raise
        try:
            os.replace(quelle, ziel)
        finally:
            quelle.unlink(missing_ok=True)
