# SQLite-Kompatibilität für alte Sortware-Versionen (Schema 11)

Dieser Patch ist für die geprüften Altversionen Sortware1, Sortware2 und Sortware3 vorgesehen. Er verbindet deren bisherige JSON-Lade- und Speicherfunktionen mit dem aktuellen Datenbankschema **V11** (`sortware.sqlite3`) und bewahrt die Unterstützung des exakt bekannten V8-Schemas. Der alte aktive Patchordner `sqlite_v8` wurde durch `sqlite_v11` ersetzt. Er aktualisiert nicht die Oberfläche oder Geschäftslogik der alten Anwendung.

## Installation

1. Alte und neue Anwendung schließen. Das vollständige Datenverzeichnis und die alte Programminstallation sichern. Bei laufender Anwendung ist eine isolierte Kopie der SQLite-Hauptdatei wegen möglicher WAL-Dateien keine vollständige Sicherung.
2. ZIP in einen eigenen Ordner entpacken. Python 3.10 oder neuer verwenden; zusätzliche Pakete benötigt der Adapter nicht.
3. Im entpackten Ordner zuerst prüfen:

   ```powershell
   python install_patch.py --project "PFAD_ZUR_ALTINSTALLATION"
   ```

4. Anschließend installieren:

   ```powershell
   python install_patch.py --project "PFAD_ZUR_ALTINSTALLATION" --apply
   ```

5. In der alten Anwendung unter Datenablage das Verzeichnis auswählen, das die aktuelle `sortware.sqlite3` enthält. Es wird der **Ordner**, nicht die einzelne Datei ausgewählt. Für einen ersten Versuch eine gesicherte Testkopie verwenden.

Der Installer prüft Prüfsummen aller zu ersetzenden Dateien und verweigert das Überschreiben einer abweichenden Altversion. Originaldateien werden unter `compat_backups/<Zeitstempel>/` gesichert. Bereits installierte, unveränderte Patchdateien werden übersprungen. Der Installer verändert keine Datenbank.

## Verhalten und Schutzmaßnahmen

- Existiert im ausgewählten Datenverzeichnis `sortware.sqlite3`, werden die unterstützten Datenzugriffe über SQLite ausgeführt. Frühere `.json`-Pfadkonstanten dienen dabei als Schlüssel; JSON-Dateien werden für diese Daten nicht neu angelegt.
- Ohne diese Datenbank bleibt die alte JSON-Ablage aktiv. Der Adapter erstellt und migriert keine Datenbank. Unbekannte Schemaversionen, defekte Datenbanken und Schreibkonflikte führen zu Fehlern statt zu einem Rückfall auf leere JSON-Daten.
- Die mitgelieferten relationalen Speicherbausteine entsprechen dem V8-Leser und der aktuellen V11-Anwendung. Das Ziel-Schema wird vor jeder Transaktion exakt geprüft; weder `database.initialize()` noch eine andere Migration wird aus dem Adapter aufgerufen. Transaktionen schützen Schreibvorgänge; die Nummernvergabe erfolgt atomar. Vor einem Schreibzugriff müssen vorhandene Daten gelesen worden sein. Ändert ein anderer Zugriff dieselbe gelesene Datensammlung, wird das Speichern verweigert und erneutes Laden erforderlich.
- Unbekannte Felder in Objekten bleiben erhalten. Bei Listen gilt das für eindeutig zuordenbare Datensätze mit einer stabilen Kennung, beispielsweise `id`. Umbenannte Datensätze ohne stabile Kennung oder mehrdeutige Kennungen können nicht zuverlässig zugeordnet werden. Das Entfernen eines Listeneintrags löscht weiterhin den betreffenden Datensatz.
- Dokumenttypen werden ohne die Selbstheilung der alten Version geladen, damit neue Eigenschaften und Vorlagenzuordnungen erhalten bleiben. Der neue Versionsmarker wird beim Speichern nicht zurückgesetzt.
- Optionaler Schreibschutz für die SQLite-Zugriffe, vor dem Start der alten Anwendung in derselben PowerShell setzen:

  ```powershell
  $env:SORTWARE_SQLITE_READONLY = "1"
  ```

  Dieser Schutz betrifft den Adapter, nicht andere Programme oder Dateizugriffe der alten Anwendung.

## Umfang und Grenzen

Enthalten sind die alte `core/storage.py` mit Adapter sowie lokale Anpassungen in den vorhandenen Modulen für Dokumenttypen, Auftragstypen, Workflows, Dashboards, Theme, Mail und Dokumenteinstellungen/-layouts. Die neuen Hilfsmodule liegen unter `core/legacy_sqlite/`. `manifest.json` enthält die Prüfsummen; `kompatibilitaet.patch` zeigt die Änderungen an den alten Quelldateien.

Die alte Oberfläche erhält dadurch keine neuen Funktionen, etwa Kreditorenlogik, neue Statusübergänge oder ReportLab-Unterstützung. Sie kann moderne Belege fachlich anders behandeln. Gemeinsamer produktiver Schreibbetrieb beider Programmversionen wird deshalb nicht pauschal zugesichert. Unbekannte Erweiterungen mit eigenen direkten JSON-Zugriffen sind nicht automatisch abgedeckt; auch das Auflisten rein in SQLite gespeicherter Themes über alte Dateisystemlisten wird nicht ergänzt. Word-Dateien, Anhänge und Designer-Dateien müssen weiterhin im Datenverzeichnis vorhanden sein.

Zum Rückbau bei geschlossener Anwendung die gesicherten Quelldateien aus dem passenden `compat_backups`-Ordner an ihre ursprünglichen Stellen zurückkopieren. Die danach ungenutzten `core/legacy_sqlite`-Module können verbleiben. Der Rückbau des Codes macht bereits gespeicherte Datenänderungen nicht rückgängig.

## Erneut bauen

Im aktuellen Projekt liegt der Generator unter `compatibility/sqlite_v11/build_patch.py`:

```powershell
python compatibility/sqlite_v11/build_patch.py --old-project "PFAD_ZUR_ALTINSTALLATION" --output "output/kompatibilitaet/Sortware3-v11"
```

Das Zielverzeichnis muss unbenutzt und außerhalb des Altprojekts sein. Pro Altversion ein eigenes Bundle erzeugen. Bei bereits installiertem, eindeutig erkanntem V8-Patch werden nur die Adapterdateien aktualisiert. Bestehende I/O-Hooks und Geschäftslogik werden nicht erneut eingehängt; unbekannte Adapterdateien werden nicht überschrieben.

Den Integrationstest im aktuellen Projekt starten:

```powershell
python compatibility/sqlite_v11/verify_upgrade.py --old-project "PFAD_ZUR_V8_SICHERUNG" --bundle "PFAD_ZUM_PATCH_BUNDLE"
```

Er verwendet ausschließlich temporäre Testdaten im Projektordner. Geprüft werden normalisierte Datenzugriffe, Felderhalt, Dokumenttypen, Konfliktschutz, Schreibschutz, JSON-Rückfall, Verzeichniswechsel, Versionsprüfung, parallele Nummernvergabe und der Installer auf einer Kopie der alten Quelldateien. Ein vollständiger Oberflächentest der alten Anwendung ist darin nicht enthalten.

## Aktualisierung am 26.12.2026

Vor der Installation wird jede Altversion vollständig gesichert. Der Installer prüft die Dateihashes, legt für die tatsächlich geänderten Dateien eine weitere versionsspezifische Sicherung samt Manifest an und ersetzt nur die geprüften Dateien atomar. Eine bereits angewendete Installation ist ohne neue Änderungen erneut prüfbar. Die 3 Altversionen behalten ihre bisherige UI und ihre jeweiligen Datenablagepfade; keine echten Datensätze, Nummernkreise oder TSE-Dateien werden bei der Patchinstallation geöffnet oder migriert.

Die ZIP-Pakete der drei Altversionen befinden sich im Unterordner `patches/`. Die alten V8-Programmpfade werden bei zukuenftigen signierten Updates nur entfernt, wenn die exakten verifizierten historischen Dateihashes noch stimmen. Die V8-Datenbankunterstuetzung verbleibt im neuen Adapter.
