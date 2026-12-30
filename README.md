# FelxiSuite Lite

<p align="center">
  <img src="docs/github/hero.png" alt="FelxiSuite Lite – Sortware Arbeitsumgebung" width="100%">
</p>

<p align="center">
  <a href="https://github.com/Schwarz-F/FelxiSuite-Lite/releases/latest"><img src="https://img.shields.io/badge/Aktuelles%20Release-Download-217346?style=for-the-badge" alt="Aktuelles Release herunterladen"></a>
  <a href="https://github.com/Schwarz-F/FelxiSuite-Lite/releases"><img src="https://img.shields.io/badge/Releaseverlauf-Changelog-3c3c3c?style=for-the-badge" alt="Releaseverlauf und Änderungen"></a>
</p>

<!-- felxisuite:version:start -->
![Version 0.3.4](https://img.shields.io/badge/FelxiSuite_Lite-0.3.4-green)

**Version:** 0.3.4 · Stabile Version
<!-- felxisuite:version:end -->

[Überblick](#überblick) · [Funktionen](#funktionen) · [Anwendungsansichten](#anwendungsansichten) · [Betriebsarten](#betriebsarten) · [Installation](#installation) · [Updates](#updates) · [Technik](#technik)

## Überblick

**FelxiSuite Lite** ist eine modular aufgebaute, native Desktop-Arbeitsumgebung für digitale Geschäftsprozesse. Unter der Bezeichnung **Sortware Arbeitsumgebung** verbindet sie Auftragsverwaltung, Dokumenterstellung, Kundenstammdaten, Warenwirtschaft, Kasse und Kommunikation in einer gemeinsamen Oberfläche.

Die Anwendung verwendet PySide6 und setzt auf eine einheitliche Bedienung: Ribbon, Sidebar, kontextbezogene Aktionen, Tabellen, Splitviews und dokumentbezogene Vorschauen. Das dunkle Standarddesign, grüne Akzente und optionale Fensterglas-Effekte bilden die visuelle Identität; die Darstellung ist anpassbar.

<p align="center">
  <img src="docs/github/dashboard-demo.png" alt="FelxiSuite Lite Dashboard mit fiktiven Belegen, Kennzahlen und Umsatzdiagramm" width="100%">
  <br><sub>Originale Windows-Oberfläche · Standarddesign · ausschließlich fiktive Beispieldaten</sub>
</p>

## Funktionen

| Modul | Funktionsumfang im lokalen Betrieb |
| :-- | :-- |
| **Dashboard** | Kennzahlen, offene Forderungen, fällige Vorgänge, Umsatzübersicht, Kassenstatus und Schnellaktionen. Individuell konfigurierbare Dashboards. |
| **Aufträge und Dokumente** | Angebote, Aufträge, Bestellungen, Lieferscheine, Rechnungen, Mahnungen und weitere Dokumenttypen. Entwürfe, Workflows, verknüpfte Folgebelege und Dokumentvorschau. |
| **Zahlungen und Abrechnung** | Teilzahlungen, Anzahlungen mit eigener Bezeichnung und Referenz, Zahlungsnachweise, Rückzahlungsfälle, Positionsrabatte und Zahlungsbedingungen. |
| **Kunden und Firmen** | Kundenstammdaten, Ansprechpartner, Adressen, kundenspezifische Zusatzfelder, Vorgangshistorie, Firmenprofile und Lieferantenbeziehungen. |
| **Warenwirtschaft (WWS)** | Artikel, Kategorien, Lagerorte, Bestände, Mindestbestände, Lieferanten, Einkauf, Wareneingang, Lagerjournal und Reports. |
| **Kasse (POS)** | Touch-orientierte Bedienung, Warenkorb, Positions- und Gesamtrabatte, Zahlarten, Bon- und Belegdruck, Kassenverwaltung, Profile und Auswertungen. Die integrierte TSE-Engine dient der Simulation. |
| **Kommunikation (Aerion)** | Firmenbezogene Mailkonten, Ordner, Posteingänge, Nachrichten, Suche, Anhänge, Entwürfe und Verknüpfungen zu Kunden und Vorgängen. |
| **Reisen und Verträge** | Reiseplanung, Hotelangebote, Zusatzleistungen, Reise- und Dienstleistungsverträge, editierbare Klauseln und Folgeaufträge. |
| **Dokumente & Vorlagen** | Nativer ReportLab Document Designer, Briefköpfe, Dokumenttypen, Variablen, Tabellen, PDF-Erzeugung und Dokumentvorschau. Konfigurierbare Ausgaben einschließlich XRechnung und ZUGFeRD, abhängig vom Dokumenttyp. |
| **Personal und Einstellungen** | Mitarbeiterverwaltung, Benutzer und Berechtigungsgruppen, Ribbon-Konfiguration, Themes, Tastaturkürzel, Drucker, Zugangsdaten und Softwareupdates. |

## Anwendungsansichten

<table>
  <tr>
    <td width="50%"><b>Auftragsverwaltung</b><br><img src="docs/github/auftraege-demo.png" alt="Aufträge mit Ribbon, Filtern und fiktiven Rechnungs- und Angebotsdaten" width="100%"><br><sub>Vorgänge, Zahlstatus und kontextbezogene Aktionen.</sub></td>
    <td width="50%"><b>Warenwirtschaft</b><br><img src="docs/github/warenwirtschaft-demo.png" alt="Warenwirtschaft mit Bestandsansicht, Lagerwert und fiktiven Artikeln" width="100%"><br><sub>Bestandsübersicht, Lagerverwaltung und Reports.</sub></td>
  </tr>
</table>

*Alle Abbildungen zeigen die tatsächlich ausgeführte Anwendung mit synthetischen Testdaten. Die Bilder können für die detailreiche Darstellung geöffnet werden. Native Glaseffekte und Fenstersteuerung können je nach Betriebssystem, Theme und Hardware variieren.*

### Dokumente gestalten statt nur ausfüllen

Der integrierte **ReportLab Document Designer** verwendet eine native PySide6-Oberfläche. Dokumentvorlagen, Briefköpfe, Variablen, Positionstabellen und Vertragselemente können in der Arbeitsumgebung bearbeitet werden. Die Vorschau und das Erstellen von Dokumenten gehören zum selben fachlichen Ablauf; eigene Vorlagen werden bei Softwareupdates nicht absichtlich ersetzt.

### Verbundene Arbeitsabläufe

Kontakte, Artikel, Dokumente, Zahlungen und E-Mails werden miteinander verknüpft. So lässt sich zum Beispiel aus einem Kundenauftrag ein Folgedokument erstellen, eine Nachricht einem bestehenden Vorgang zuordnen oder eine Rechnung mit bereits erfassten Anzahlungen abrechnen.

## Betriebsarten

| | **Lokal** | **Serverbetrieb (Entwicklungs-/Pilotstand)** |
| :-- | :-- | :-- |
| Daten | SQLite und lokales Datenprofil | Zentrale API mit PostgreSQL |
| Nutzung | Eigenständige Desktop-Installation | Mehrere autorisierte Arbeitsplätze als Entwicklungsziel |
| Oberfläche | Originale Sortware-Oberfläche | Dieselben nativen Module und Bedienelemente, soweit angebunden |
| Status | Primärer Einsatz- und Testmodus | Schrittweise Integration; nicht sämtliche lokalen Funktionen freigegeben |

Im Serverbetrieb werden Anmeldungen, Rechte, Firmenbereiche und der Datenaustausch zentral verwaltet. Viele Stammdaten-, Entwurfs-, Warenwirtschafts-, Kommunikations- und Vorlagenfunktionen sind im Entwicklungsstand angebunden. Verbindliche Ausstellungen, Zahlungen, Kassenabschlüsse, TSE sowie weitere Fachprozesse sind zum Teil noch auf isolierte Pilotabläufe beschränkt. Der Serverbetrieb ist daher **noch nicht produktionsreif**.

## Installation

1. Das [aktuelle Release](https://github.com/Schwarz-F/FelxiSuite-Lite/releases/latest) öffnen und das vollständige **FelxiSuite-Quellcode.zip** herunterladen.
2. In einen eigenen Programmordner entpacken. Eine vorhandene Installation nicht einfach mit einem beliebigen Archiv überschreiben; dafür gibt es den signierten Update-Weg.
3. Eine Python-Umgebung mit den passenden Paketen für das Betriebssystem vorbereiten.

<details>
<summary><b>Windows</b> (primäre Testplattform)</summary>

Im Programmordner in PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe main.py
```

</details>

<details>
<summary><b>macOS</b> (Apple Silicon und Intel, Hardwareabnahme laufend)</summary>

Im Programmordner im Terminal:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
PYTHON="$PWD/.venv/bin/python" zsh tools/start_macos.command
```

Der Starthelfer prüft die benötigten Pakete sowie den passenden Aerion-Mailkern. Für bestimmte optionale Dokument-, Druck- und OCR-Funktionen gelten die jeweiligen Systemvoraussetzungen. Die macOS-Hardwareabnahme des neuesten Releases ist noch nicht abgeschlossen.

</details>

## Updates

Für normale Aktualisierungen **Einstellungen → Softwareupdates → Nach Updates suchen** verwenden. Der Update-Check erkennt veröffentlichte stabile GitHub-Releases; Vorabversionen können separat berücksichtigt werden.

| Datei im Release | Zweck |
| :-- | :-- |
| `FelxiSuite-Quellcode.zip` | Vollständiger Quellstand für Neuinstallationen. |
| `FelxiSuite-Update.zip` | Kumulativer, signierter Updatepfad (technischer Asset-Name `FelxiSuite-source.zip`). |
| `FelxiSuite-Update.sha256` | SHA-256-Prüfsumme des Updatearchivs. |

**Update von 0.3.2:** Das aktuelle 0.3.4-Update wird bei bereits eingerichtetem Herausgeber-Prüfschlüssel ohne manuellen Reparaturpatch akzeptiert. Die automatische zweite Installationsphase stellt die zusätzlichen Server-Komponenten bereit. Der originale 0.3.2-Download und der zweistufige Windows-Neustart wurden isoliert erfolgreich geprüft. 0.3.3 akzeptiert denselben Patch. Für ältere Basisversionen wie 0.2.9 und 0.3.0-beta.2 steht [`tools/install_signed_update.py`](tools/install_signed_update.py) im vollständigen Quellpaket zur Verfügung; das aktuelle Werkzeug muss separat vertrauenswürdig bezogen werden.

> [!IMPORTANT]
> Vor einem Update das Datenprofil einschließlich eigener Dokumente und Vorlagen sichern. Signierte Updates prüfen Ed25519-Signaturen und SHA-256-Dateihashes; ausschließlich exakt bekannte, unveränderte historische Programmdateien werden zur Ausmusterung freigegeben. Bearbeitete Dateien, eigene Vorlagen und Datenprofile bleiben vom automatischen Löschen ausgenommen. Ein Rollback ist Bestandteil des Installationsverfahrens.

## Technik

| Ebene | Umsetzung |
| :-- | :-- |
| Desktop | Python, PySide6 / Qt, native UI-Komponenten |
| Dokumente | ReportLab, PDF-Verarbeitung, strukturierte E-Rechnungsdaten |
| Lokal | SQLite und profilspezifische Datenspeicherung |
| Zentral | HTTP-API, PostgreSQL, containerisierte Testumgebung |
| Mail | Integrierter Aerion-Mailkern, IMAP/SMTP und Mail-Workflows |
| Distribution | GitHub-Releases, signierte kumulative ZIP-Updates und Prüfsummen |

<details>
<summary><b>Projektstruktur für Entwicklung und Tests</b></summary>

- `application/`, `core/`, `domain/`, `repositories/` – Fachlogik, Datenspeicherung und Migrationen
- `ui/`, `tabs/`, `pos/`, `wws/` – native Oberflächen und Bedienabläufe
- `documents/`, `pdfs/`, `services/`, `integrations/` – Dokumente, Ausgabe und Integrationen
- `server/` – zentrale API und PostgreSQL-Fachdomänen
- `tools/`, `scripts/`, `compatibility/` – Start-, Update-, Migrations- und Kompatibilitätswerkzeuge
- `tests/`, `docs/` – Entwicklungsprüfungen und technische Dokumentation im Entwicklungsprojekt

Testabhängigkeiten wie `pytest` werden separat installiert. Regressionstests sollten ausschließlich in isolierten Testprofilen ausgeführt werden. Echte E-Mails, Zahlungen, Druck- und Bestandsbuchungen sind hierfür nicht erforderlich.

</details>

## Feedback und bekannte Grenzen

Fehlerberichte und Funktionswünsche können aus der Anwendung über **Datei → Tickets** eingereicht werden, sofern die entsprechende Ticket-Konfiguration eingerichtet ist. Diagnosen oder Anhänge sollten keine fremden oder vertraulichen Geschäftsdaten enthalten. Zur Fehlerbeschreibung helfen Version, Betriebssystem, betroffener Ablauf und reproduzierbare Schritte.

- Der zentrale Serverbetrieb befindet sich weiterhin im Entwicklungs-/Pilotstadium.
- Die integrierte TSE-Testengine ist **nicht zertifiziert**; für einen produktiven fiskalischen Einsatz gelten die jeweiligen Anforderungen und eine dafür zugelassene TSE.
- Format- und Anwendungstests ersetzen keine vollständige rechtliche oder steuerliche Konformitätsprüfung im jeweiligen Einsatzfall.
- Echte macOS-Hardwaretests und weitere Mehrbenutzerprüfungen bleiben Teil der Entwicklung.

Die Änderungen pro Version stehen im [GitHub-Releaseverlauf](https://github.com/Schwarz-F/FelxiSuite-Lite/releases). Für frühere Entwicklungsstände sind die [0.3.2-Patchnotes](core/release_payload/patchnotes-0.3.2.md) und [0.3.1-Patchnotes](core/release_payload/patchnotes-0.3.1.md) verfügbar.

## Datenschutz und Lizenz

Geschäftsdaten und Zugangsdaten werden nicht mit den Quellpaketen veröffentlicht. Private Signierschlüssel gehören nicht ins Repository oder in Updatepakete. Für die Nutzung gelten die ausdrücklich festgelegten Lizenzbedingungen.

---

<p align="center"><sub>FelxiSuite Lite · Sortware Arbeitsumgebung</sub></p>
