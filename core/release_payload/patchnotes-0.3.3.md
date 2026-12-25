# FelxiSuite Lite 0.3.3 – Entwicklung

- Der offizielle öffentliche Ed25519-Prüfschlüssel ist ab dieser Version im Client enthalten. Neue Installationen benötigen für reguläre signierte Updates keine manuelle PEM-Einrichtung. Eigene ausdrücklich eingerichtete Prüfschlüssel behalten Vorrang; ungültige externe Schlüssel führen weiterhin zum Abbruch. Alle Manifest- und Datei-Hashprüfungen bleiben verpflichtend.

- Server-Folgebelegentwürfe: „Daten prüfen“ zeigt fehlende typabhängige Datumsangaben und unvollständige abweichende Lieferadressen. Die Vorbereitung bleibt unverbindlich.

- Lokaler Login: Serverstatus, Prüfschaltfläche, letzte Serverprüfung und Hintergrund-Netzwerkabfragen entfallen vollständig im lokalen Modus. Die gespeicherte Serveradresse bleibt in der Datenquellenauswahl erhalten; im tatsächlichen Servermodus bleibt die Erreichbarkeitsprüfung aktiv.

- Server-Auftragsribbon: „Ausgabe prüfen“ zeigt fehlende Empfänger-/Firmendaten, die gebundene zentrale Vorlagenrevision, das daraus abgeleitete Nummernformat und erkennbare Nummernkreis-Konflikte. Keine Nummernreservierung oder verbindliche Ausgabe.
- Login: Ersteinrichtungshinweis wird entsprechend der tatsächlichen Fensterbreite umgebrochen. Der Serverlogin lädt den lokalen Dokument-/Speicherstack nicht mehr vor der Anmeldung.

- Zentrale Folgebelegvorschau: ReportLab rendert den gespeicherten Stand und die exakt zugeordneten Vorlagen-/Briefkopfrevisionen jetzt serverseitig in einem getrennten, begrenzten Prozess. Der Desktop erhält die geprüften PDF-Bytes, ohne erneutes lokales Rendern. Erneute Live-Prüfung bei parallelen Änderungen. Jede Seite bleibt als unverbindlicher Entwurf gekennzeichnet. Das Docker-Image verwendet den gemeinsamen Renderer mit einer expliziten Quellcode-Allowlist.

- Kasse: Der %-Button (F7) öffnet bei ausgewählter Artikelzeile den Positionsrabatt. Prozent/EUR und Wechsel zum Belegrabatt direkt im Touchdialog. Rabatte werden positions- und steuergenau zugeordnet, bei Mengen-/Tarifänderung begrenzt und mit der Zielposition entfernt.

- Zentrale Bestellbestätigung: interner ReportLab-Ausgabekandidat mit exakter Nummer, Pflichtdaten und gebundenen Vorlagen sowie unveränderliche PDF-Archivgrundlage. Transaktionale Nummernvergabe und Archiv speichern gemeinsam oder rollen zurück. Noch keine verbindliche Ausgabe im Client oder Laufzeit-API freigeschaltet.

- Rechnungs-, Auftrags- und Positionseditor: Derselbe Rabattdialog fragt jetzt ausgewählten Artikel oder gesamten Beleg ab. Positionsnachlässe werden über eine stabile ID direkt beim Artikel geführt und erscheinen in der PDF-Ausgabe mit konkretem Artikelnamen und Artikelnummer. Prozent folgt der Positionssumme, Euro bleibt bis zur Höhe des Positionswertes fest. Belegrabatte beziehen sich auf die Summe nach Positionsnachlässen.

- Positionsrabatt: eigene editierbare Rabattspalte im Rechnungs-/Auftrags- und Positionseditor, kein separater sichtbarer Rabattpunkt mehr. In der PDF-Rechnung steht der Rabatt innerhalb derselben Position. Originalpreis, reduzierte Summe und Steuer bleiben konsistent, auch beim Verschieben oder Löschen. Flache Tabellenkopf-Ecke ohne überlagerten Eckbutton.
- Rabattdialog: Mindestmaße nach Anwendung des Styles, keine überlappenden Zifferntasten, feste Bestätigen-/Abbrechen-Leiste auch auf kleinen Bildschirmen.
- Ribbon: Workflowaktion „Offen“ standardmäßig groß; Umschalt-Icon für die Ribbon-Größe ist ein klarer, themeabhängiger SVG-Pfeil in beiden Zuständen. Individuelle Ribbon-Einstellungen bleiben erhalten.

- Rechnungsausgabe: Originalbelastung und negativer Positionsrabatt erscheinen übereinander in derselben Betragszelle; Gesamtsumme und offener Saldo bleiben nach Abzug korrekt. Mehrere unabhängige Belegrabatte lassen sich nacheinander hinzufügen; die Steueraufteilung wird je Rabattgruppe berechnet. Inline-Zelleditoren decken den Modelltext auch bei Aero/Acrylic vollständig ab.
- PayPal: Empfänger-E-Mail und optionaler PayPal.Me-Basislink je lokalem Firmenprofil und Beleg. Separater optionaler QR-Code für den offenen EUR-Betrag bei Ausgangsrechnungen/Zahlungsanforderungen; keine Zahlung oder automatische Verbuchung. Eigene ReportLab/Word-Vorlagen können den PayPal-QR positionieren.

- Kassenverwaltung, Kasse & Abschluss: Z-Berichte lassen sich nach der Auswahl erneut über „Drucken“ (A4 mit Druckerauswahl) oder „Bon drucken“ (konfigurierter Bondrucker) ausgeben. Nachdruck verwendet den gespeicherten Bericht ohne neuen Abschluss, Kassenbuchung oder Belegnummer. Ribbon-Aktionen sind konfigurierbar.

- Rechnung: Beschriftung des Positionsrabatts und negativer Gegenbetrag sind exakt auf derselben Höhe ausgerichtet, auch bei mehrzeiligen oder umgebrochenen Artikelbeschreibungen.
- Kassenverwaltung: Die beiden Druckaktionen werden bei älteren individuell verkürzten Ribbon-Konfigurationen einmalig ergänzt, auch wenn dort kein PDF-Export vorhanden war. Spätere bewusste Änderungen bleiben erhalten.

- Kassenverwaltung: Fehlende explizite Rechtezuordnungen für neue Ribbon-Aktionen nachgetragen. Dadurch erscheinen Drucken/Bon drucken und weitere zugewiesene Verwaltungsbefehle jetzt auch nach Anmeldung; das vorhandene Exportrecht bleibt erforderlich.

- Kasse: Rabattspalte direkt bei der jeweiligen Artikelposition zwischen Einzelpreis und Summe. Positionsrabatte per Doppelklick ändern oder mit 0 entfernen; eigene Belegrabatte bleiben verfügbar, Buchungs- und Bonlogik unverändert.
- Benutzer und Rechte: moderne Gruppenliste mit integrierten Symbolaktionen, erhaltener Auswahl und angepasster Zeilenhöhe. Alle 61 lokalen Rechte sind genau einmal im Kategorienbaum vertreten; fehlende Ribbon-Zuordnungen aus Firmenprofilen, Kundenansicht, Lieferanten und optionalen Mailbefehlen ergänzt. Beschriftungen präzisiert. Firmenprofil-Löschung prüft zusätzlich das vorhandene Löschrecht. Keine automatischen neuen Rechtevergaben.

- Bon-Ausgabe: Rabatttext auf „Rabatt“ verkürzt; eindeutig zugeordnete Nachlässe stehen direkt unter dem Artikel, ohne Erklärung oder Artikelnummer. Steuern, Beträge und gespeicherte Belege bleiben unverändert (33 Regressionstests).

- Firmenprofile / Aerion: Beleg-E-Mail und Standard-Absender werden bei der Auswahl direkt gespeichert; der wiederholte Profilrefresh setzt die Auswahl nicht mehr zurück. Die separate Reise-IMAP-Konfiguration und parallele automatische Legacy-Abfrage entfallen zugunsten eines zentralen Reise-Antwortkontos. Verbindliche Ausgaben prüfen die passende Kontenzuordnung. Historische Nachweise bleiben über Kommunikation erreichbar; keine Kennwörter werden migriert oder kopiert.

- Server-Entwicklung: Nummerierte Folgebelegentwürfe sind gegen Änderungen und neue Entwurfsvorschauen gesperrt; parallel laufende veraltete Transaktionen werden abgewehrt. Internes Rücklesen prüft die archivierten PDF-Bytes, Nummer und exakten eingefrorenen Datenstand. Die Archiv-API und produktive Ausgabe bleiben deaktiviert.
- Regression: Z-Bericht-Nachdruck mit aktivem Benutzerrecht aus alter Ribbon-Konfiguration und PayPal-QR nach Positionsrabatt, Belegrabatt und Teilzahlung im tatsächlich erzeugten PDF geprüft.

- Kommunikation: Automatischer Abruf von „Alle Posteingänge“ beim Öffnen, sofortige Cache-first-Anzeige, kontobezogene Hintergrundaktualisierung und schneller Wechsel innerhalb der Sitzung. Verschlüsselte dauerhafte Offline-Kopien bleiben opt-in; Aktivierung lädt vorhandene Posteingänge automatisch.
- Browser-Altmodus entfernt. Drei ehemalige Browser-Shell-/Ribbon-/Dialog-Dateien werden bei zukünftigen signierten Updates ausschließlich bei exakt bestätigtem historischen Datei-Hash entfernt. Individuell veränderte Dateien bleiben erhalten.

- Sidebar-Modus: AeroUI/Acrylic verwendet jetzt denselben nativen DWM-Fensterrahmen wie Ribbon, einschließlich transparenter Flächen und echter Windows-Fenstersteuerung. Start und Live-Wechsel respektieren den gewählten Anzeigemodus. Separater rahmenloser Modus entfernt; gespeicherte Browser-/Frameless-Werte migrieren auf Sidebar/Ribbon, andere Einstellungen bleiben erhalten.

- Servermodus: neues natives Administrator-Modul mit gesichertem Firmen-/Mandantenkontext, Server-/Schema-Version, Erreichbarkeit, aktiven Sitzungen, freigegebenen Fachmodulen und Datensatzstatistiken sowie revisionsgesichertem Betriebshinweis und Aktualisierungsintervall. In lokalen Sitzungen und für normale Benutzer nicht verfügbar.
- Server-Entwicklung: separat aktivierbarer interner Bestellbestätigungsarchiv-Pilot mit autorisierter Bestätigung über „Ausgabe prüfen“, transaktionaler Nummer/PDF-Archivierung, exakter Wiederholung und unveränderlicher PDF-Anzeige in der normalen Auftragsliste. Keine externe Ausstellung, Mail-, Lager- oder Zahlungsbuchung.

- Servermodus: intern archivierte Bestellbestätigungen über die normalen Ribbon-Aktionen Drucken/PDF exportieren direkt aus den erneut verifizierten Archivbytes ausgeben. Kein Neu-Rendern, keine neue Nummer, keine lokale Belegablage. Native Druckerauswahl, expliziter Exportpfad, Scope-/Auswahlschutz und Schutz vorhandener Zieldateien.

- Servermodus: E-Mail-Entwürfe zu archivierten Bestellbestätigungen über das normale Aufträge-Ribbon. Persönlich und zentral gespeichert, Empfängervorschlag nur bei exakt passender Kundenrevision, feste PDF-Archiv-Referenz, Revisions-/Mandantenschutz. Kein automatischer oder tatsächlicher Versand, keine lokalen Konto-Zugangsdaten.

- Servermodus: Mailkonten im Firmenprofil mit versionierten persönlichen oder firmenweit verfügbaren Absenderidentitäten, Deaktivierung und exakter Von-Auswahl im zentralen Archiv-Mailentwurf. Fremde, veraltete und deaktivierte Bindungen werden abgelehnt. Noch keine Provider-Verbindung, keine gespeicherten Mailzugangsdaten und kein Versand.

- Servermodus: getrennter Aerion-SMTP-Adapter für explizit vom Serverbetreiber provisionierte Absender (Windows amd64, Linux amd64/arm64). Verbindungsprüfung mit TLS/STARTTLS, exakter Firma/Absenderrevision, ohne lokale Zugangsdaten und ohne Nachrichtenversand.

- Servermodus: separat freigebbarer, ausdrücklich bestätigter Versand archivierter Bestellbestätigungen über Aerion mit exakt unverändertem PDF, zentralem Versandjournal, revisionsgeprüfter Absender-/Entwurfsbindung und firmenweiter Doppelversand-Sperre. Unklarer SMTP-Status bleibt gesperrt. Native Kommunikation enthält den persönlichen Ausgang samt Statusfiltern, Nachrichtendetails und Original-Belegvorschau; keine Neu-Nummerierung.

- Datenquelle: Wechsel zwischen lokalem Login und Serverlogin ohne neuen Prozess; Sitzungen und laufende Anfragen werden getrennt, Profilsperren ordnungsgemäß freigegeben. Ein anderer lokaler Datenordner erfordert vorerst weiterhin einen Neustart.
- Server-Ribbon: angebundene Originalmodule verwenden die gemeinsamen Standarddefinitionen mit denselben Symbolen, Gruppierungen und Beschriftungen. Noch nicht angebundene Aktionen erhalten keine lokalen Fallbacks.
- Server-Mail (Entwicklung): optionaler lesender IMAP-Pilot mit TLS, UIDVALIDITY-Prüfung, begrenztem sitzungsbezogenem Cache und autorisierter Vorschau. Kein Versand, Lesen-Markieren, Verschieben oder Löschen über diesen Pilotpfad. Separate Betreiberfreigabe der Zugangsdaten erforderlich.

- Native Server-Kommunikation: kein separater Mail-Pilotbildschirm mehr. Der Original-Aerion-Tab mit Mailkarten, Ordnern, Suche, Vorschau und natürlichem Ribbon wird direkt mit der Serverdatenquelle verbunden. Zentraler INBOX-Cache und Archivversandverlauf sind lesbar; alle weiteren zentralen Mailbefehle müssen noch anbunden werden.
- Gemeinsame Standardpalette und Dashboard-/Tabellenoptik auch im Servermodus; der Live-Abgleich und Statusmeldungen befinden sich in der gewöhnlichen Statusleiste. Lokale Themes und Anwendungsdaten werden nicht als Serverprofil-Fallback gelesen.

- Server-Dashboard: ursprünglicher gemeinsamer Dashboard-Widgetbaum und automatische Startseite statt vier vereinfachter Pilotkarten. Zentral belegbare Kennzahlen werden aus dem Firmenkontext gelesen. Noch nicht angebundene Finanz-/Kassenfelder sind ausdrücklich nicht verfügbar; keine erfundenen Nullwerte.
- Artikel: der Seitenbutton „Artikel anlegen“ und sein leerer Layoutbereich entfallen, solange die Original-Ribbon-Aktion verfügbar ist. Standardaktionen im Kunden- und Lieferantenbereich übernehmen ihre originale Position im Splitview beziehungsweise Ribbon.
- Dokumente & Vorlagen: originaler Haupttab und Originaldialoge an zentrale Revisionsregistry angeschlossen; keine separate Einstellungsseite „Vorlagen & Briefköpfe“. Noch nicht angebundene Typfunktionen bleiben deaktiviert.

- Server-Einstellungen verwenden den originalen Ribbon-Editor und die originale Darstellungsseite. Rein optische Arbeitsplatzpräferenzen sind separat je Server, Benutzer und Unternehmen gespeichert; keine Änderung zentraler Geschäftsdaten oder Übernahme lokaler Profile. Benutzerdefinierte Ribbon-Anordnung, Gruppierung, Symbol, Größe und Anzeige sowie Standard-/eigene Themes verwenden die vorhandenen Komponenten. Noch nicht angebundene native Glaseffekte bleiben als solche kenntlich.
- Word-Ausgabe: PayPal-QR-Variable vollständig initialisieren und bei unterstützter offener Rechnung als verifiziertes QR-Bild einbetten. Nicht passende Dokumente werden ohne QR exportiert, temporäre Dateien sicher bereinigt; kein Zahlungsaufruf. Auch Reisekosten-DOCX-Erstellung wieder geprüft.

- Globale Suche: im Serverbetrieb dieselbe ursprüngliche Suchmaske statt Filterung nur der aktiven Tabelle. Autorisierte zentrale Belegstände, Kunden und Artikel, exakte Revisions-/Scope-Prüfung beim Öffnen, Originalvorschau und Navigation. Begrenzte oder fehlende Bereiche werden ausdrücklich kenntlich gemacht.
- Modulnavigation: identische Unterseiten-Reihenfolge und gemeinsamer nativer Scroll-Fallback für bereits angebundene Einstellungen und WWS-Unterseiten; Laufzeitvergleich gegen Original-Widgets und Standardribbon im lokalen Testprofil.

- Windows-Serverbetrieb: Original-Aero-/Acrylic-Fensterrahmen im normalen Arbeitsplatz, getrennte Glaswahl und Inhaltsstufe je Benutzer/Firma. Saubere Effektabschaltung bei Abmeldung/Firmenwechsel, gleiche native Caption/F11-Logik.
- Kommunikation: zentraler Gelesen-/Ungelesen-Zustand im Original-Aerion-Ribbon und beim erfolgreichen Öffnen der Nachricht (separate ausdrückliche Betreiber-/Kontofreigabe). Aktualisierte native Mailworker für Windows AMD64, Linux AMD64/ARM64; keine sonstigen IMAP-Flagänderungen.

- WWS: originales Lagerjournal im Serverbetrieb mit zentralen Lagerbewegungen, Mengen, Benutzer, Lagerort, Zeitpunkt und Filtern; Leseberechtigung und Firmenkontext strikt geprüft. Fehlende historische Warenwerte ausdrücklich nicht als 0 EUR dargestellt.
- Lagerjournal: keine doppelte Filter-Zurücksetzen-Aktion; die native Seitenaktion erscheint nur als Fallback bei individueller Ribbon-Anpassung.

- Dashboard: drei tatsächlich neueste zentrale Dokumentstände in der ursprünglichen Dokumentkachel, korrekte Sortierung nach Serveränderungszeitpunkt, erkennbare Entwurfs-/interne Archivstände und exakte native PDF-Vorschau. Keine lokalen Ersatzdaten oder erfundenen Geldbeträge.

- Einstellungen: originale Tastaturseite und Shortcut-Übersicht im Serverbetrieb, benutzer-/firmenbezogene Belegung, nur autorisierte native Aktionen; Legacy/POS und noch fehlende Aktionen sind deaktiviert.
- WWS: originale Reports mit tatsächlichen zentralen Bewegungen und erfassten Unterbeständen, Zeitraumfilter und Lagerorten. Keine Schätzung fehlender historischer Geldwerte oder ungebuchter Bestände; doppelte Refresh-Buttons entfallen mit konfigurierbarem Fallback.

- Ribbon: gleiche native Standardreihenfolge und Seitenbelegung im Servermodus. Noch nicht freigegebene Befehle erben keine fremden Callback-Freigaben; explizite Server-Prädikate greifen auch bei bestandsunabhängigen Lageraktionen und benutzerdefinierten Ribbon-Einstellungen.

- Zentrale Zahlungsbedingungen: originales Einstellungsformular, unternehmensgebundene Revisionen und Rechteprüfung für Skonto- sowie Mahnfristen/-gebühr-Definitionen. Kein rückwirkender Rechnungseingriff, keine automatischen Zahlungen oder Mahngebühren; separate zentrale Rechnungsabläufe folgen.
- Allgemein: originale Einstellungen mit individuell ein-/ausblendbaren freigegebenen Arbeitsbereichen und echter Fenster-/Unterseiten-Rücksetzung, getrennt nach Server, Benutzer und Unternehmen. Ausgeblendete Tabs werden auch bei Direktnavigation und Tastenkürzeln respektiert.
- Server-Container: gemeinsames reines Zahlungsbedingungen-Wertemodul und additives SQL-Schema explizit in die Pflichtdateiliste aufgenommen.
