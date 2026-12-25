# FelxiSuite Lite

Die zentrale Arbeitsumgebung für digitale Geschäftsprozesse.

<!-- felxisuite:version:start -->
![Version 0.3.3](https://img.shields.io/badge/FelxiSuite_Lite-0.3.3-green)

**Version:** 0.3.3 · Stabile Version
<!-- felxisuite:version:end -->

## Funktionsbereiche

Aufträge und Rechnungen, Kunden und Firmen, Warenwirtschaft, POS, Personal,
Dokumentvorlagen und ReportLab Designer, Benutzerrechte und GitHub-Updates.

## Installation

Python-Umgebung erstellen, `python -m pip install -r requirements.txt` ausführen
und die Anwendung mit `python main.py` starten. Windows ist die primäre Testplattform.

## Updates

FelxiSuite Lite prüft Ed25519-signierte ZIP-Patches gegen den in der vertrauenswürdigen Installation fest hinterlegten öffentlichen
Herausgeberschlüssel. Explizite externe Prüfschlüssel bleiben vorrangig; ungültige
oder nicht lesbare eigene Schlüssel werden niemals stillschweigend ersetzt. Das signierte Manifest
enthält die SHA-256-Prüfsummen der Nutzdateien. Die signierte Altdateiliste entfernt ausschließlich bekannte unveränderte historische Programmdateien. Bearbeitete Dateien, eigene Vorlagen und Datenprofile bleiben erhalten; Wiederherstellung erfolgt über die Update-Sicherung. Für den direkten Umstieg von
0.2.9 und 0.3.0-beta.2 steht das Prüf- und Installationswerkzeug
`tools/install_signed_update.py` zur Verfügung. Bei älteren Installern das aktuelle, separat vertrauenswürdig bezogene Werkzeug aus dem vollständigen Quellpaket verwenden; die Altinstaller kennen die erweiterten Dateipfade und die Löschliste noch nicht.

## Projektstruktur

- `application/`, `core/`, `domain/` und `repositories/` enthalten Fachlogik,
  Datenspeicherung und SQLite-Migrationen.
- `ui/`, `tabs/`, `pos/` und `wws/` enthalten die PySide6-Oberfläche und die
  Bedienabläufe.
- `documents/`, `pdfs/` und `services/` erzeugen und verarbeiten Dokumente.
- `tests/` und `docs/` enthalten Regressionstests und Entwicklungsberichte.

## Lokale Freigabe

Der lokale Quellstand ist 0.3.2. Siehe die Changelogs zu
[0.3.2](core/release_payload/patchnotes-0.3.2.md) und
[0.3.1](core/release_payload/patchnotes-0.3.1.md).
Der private Herausgeberschlüssel gehört nicht in das Projekt oder ein ZIP.
Andere Installationen benötigen den passenden öffentlichen Prüfschlüssel auf
einem getrennten, vertrauenswürdigen Weg.

Die Testabhängigkeit `pytest` wird separat installiert. Die Tests lassen sich
mit der Qt-Plattform `offscreen` in einem separaten Datenprofil ausführen.

## Datenschutz und Lizenz

Keine Geschäftsdaten oder Zugangsdaten veröffentlichen. Die TSE-Testumgebung
ist nicht zertifiziert. Es gelten die ausdrücklich festgelegten Lizenzbedingungen.
