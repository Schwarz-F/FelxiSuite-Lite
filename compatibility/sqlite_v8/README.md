# SQLite-Kompatibilität für die alte Sortware-Version

Dieser Patch wurde für die bereitgestellte Altversion unter `F:/Coding/PYthon/Sortware_NEW_UI` erstellt. Er verbindet deren bisherige JSON-Lade- und Speicherfunktionen mit der aktuellen relationalen Datenbank `sortware.sqlite3`, **Schema 8**. Er aktualisiert nicht die Oberfläche oder Geschäftslogik der alten Anwendung.

## Installation

1. Alte und neue Anwendung schließen. Das vollständige Datenverzeichnis und die alte Programminstallation sichern. Bei laufender Anwendung ist eine isolierte Kopie der SQLite-Hauptdatei wegen möglicher WAL-Dateien keine vollständige Sicherung.
2. ZIP in einen eigenen Ordner entpacken. Python 3.10 oder neuer verwenden; zusätzliche Pakete benötigt der Adapter nicht.
3. Im entpackten Ordner zuerst prüfen:

   ```powershell
   python install_patch.py --project "F:/Coding/PYthon/Sortware_NEW_UI"
   ```

4. Anschließend installieren:

   ```powershell
   python install_patch.py --project "F:/Coding/PYthon/Sortware_NEW_UI" --apply
   ```

5. In der alten Anwendung unter Datenablage das Verzeichnis auswählen, das die aktuelle `sortware.sqlite3` enthält. Es wird der **Ordner**, nicht die einzelne Datei ausgewählt. Für einen ersten Versuch eine gesicherte Testkopie verwenden.

Der Installer prüft Prüfsummen aller zu ersetzenden Dateien und verweigert das Überschreiben einer abweichenden Altversion. Originaldateien werden unter `compat_backups/<Zeitstempel>/` gesichert. Bereits installierte, unveränderte Patchdateien werden übersprungen. Der Installer verändert keine Datenbank.

## Verhalten und Schutzmaßnahmen

- Existiert im ausgewählten Datenverzeichnis `sortware.sqlite3`, werden die unterstützten Datenzugriffe über SQLite ausgeführt. Frühere `.json`-Pfadkonstanten dienen dabei als Schlüssel; JSON-Dateien werden für diese Daten nicht neu angelegt.
- Ohne diese Datenbank bleibt die alte JSON-Ablage aktiv. Der Adapter erstellt und migriert keine Datenbank. Unbekannte Schemaversionen, defekte Datenbanken und Schreibkonflikte führen zu Fehlern statt zu einem Rückfall auf leere JSON-Daten.
- Die mitgelieferten relationalen Speicherbausteine entsprechen der aktuellen Anwendung. Transaktionen schützen Schreibvorgänge; die Nummernvergabe erfolgt atomar. Vor einem Schreibzugriff müssen vorhandene Daten gelesen worden sein. Ändert ein anderer Zugriff dieselbe gelesene Datensammlung, wird das Speichern verweigert und erneutes Laden erforderlich.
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

Im aktuellen Projekt liegt der Generator unter `compatibility/sqlite_v8/build_patch.py`:

```powershell
python compatibility/sqlite_v8/build_patch.py --old-project "F:/Coding/PYthon/Sortware_NEW_UI"
```

Das Zielverzeichnis muss unbenutzt sein; alternativ mit `--output` einen neuen Pfad angeben.

Den Integrationstest im aktuellen Projekt starten:

```powershell
python compatibility/sqlite_v8/verify_patch.py --old-project "F:/Coding/PYthon/Sortware_NEW_UI"
```

Er verwendet ausschließlich temporäre Testdaten im Projektordner. Geprüft werden normalisierte Datenzugriffe, Felderhalt, Dokumenttypen, Konfliktschutz, Schreibschutz, JSON-Rückfall, Verzeichniswechsel, Versionsprüfung, parallele Nummernvergabe und der Installer auf einer Kopie der alten Quelldateien. Ein vollständiger Oberflächentest der alten Anwendung ist darin nicht enthalten.
