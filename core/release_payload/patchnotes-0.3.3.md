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

- Update-Kompatibilität: Trennung der strengen Veröffentlichungsfreigabe von der stabilen Verbraucher-Pfadprüfung. Signierte Programm- und Plattformdateien können künftig ohne Einzelpfadliste der Altversion installiert werden; Katalog-/SHA-256-, Signatur-, Profil- und Rückrollschutz bleiben aktiv. Der Herausgeber prüft die vom Verbraucher verwendeten Regeln bereits bei der lokalen Paketerstellung. Übergang aus öffentlich veröffentlichtem 0.3.3 mit beiden vollständigen Testpaketformen erfolgreich verifiziert.

- Dokumentgestaltung: einheitliche native Standard-ReportLab-Layouts für Brief, Mahnung und weitere Belege; doppelte Titel/Briefköpfe sowie alte Vollraster der System-Positionstabellen beseitigt. Unveränderte Systemvorlagen werden aktualisiert, eigene Entwürfe und archivierte PDFs bleiben geschützt. Abweichende Profilkopien können über die Vorlagenverwaltung mit Sicherung ersetzt werden.
- Auftragsbaum: sichtbare themegerechte Aufklapppfeile; Mahnungszeilen öffnen, drucken und exportieren ihre eigene archivierte PDF-Fassung anstatt der Ursprungsrechnung. Fehlende/mehrdeutige Fassungen werden gemeldet, keine stillen Ersatz-PDFs.

- Mahntext: eine eindeutige Stufenbezeichnung (keine Wiederholung von „2. Mahnung“), korrigierter Standardtext, keine fremden Kassen-/TSE-Nachweise und kein übernommener Rechnungsaussteller auf einer neu ausgestellten Mahnung.
- Server-Arbeitsplatz: originaler Sidebar-/Ribbon-Ansichtswechsel mit Scope-Einstellungen, echten nativen Windows-Glaseffekten, Rechteprüfung und Rückrollpfad. Originale Kunden-Vorgangshistorie liest autorisierte zentrale Belegstände und nutzt deren exakte Vorschau; keine erfundenen Zahlungsdaten.

- Issuer: im Standard-ReportLab-Editor als sichtbares, gestaltbares Dokumentfeld; authentifizierte Identität beim tatsächlichen Erstellen eingefroren. Word-/PDF- und native Vertragsausgabe vereinheitlicht, unbekannte historische Issuer ausdrücklich als nicht dokumentiert. Zentrale Entwürfe und Archive speichern die jeweiligen tatsächlichen Ersteller bzw. Aussteller getrennt; keine Änderung alter PDFs.
- TSE: nur tatsächliche Kassenabschlüsse erzeugen weiterhin Test-TSE-Daten. Normale Dokumente und Workflow-Folgebelege verwenden keine Dokumenttyp-TSE-Regeln mehr; obsolete Schalter und normale TSE-Einblendung entfernt. Historische Nachweise bleiben gespeichert, vorhandene POS-Ausgaben unverändert.
- Designvorlagen: technische „Word-Gegenstück“-Namen durch klare Dokumentbezeichnungen ersetzt, angezeigte Typen vereinheitlicht und Liste alphabetisch geordnet. ReportLab ist die Standardauswahl, Word weiterhin separat verfügbar. Vorlagen-IDs, Zuordnungen, individuelle Inhalte und historische Revisionen bleiben unverändert.

- Designvorlagen-Vorschau: ReportLab-Bibliotheksrenderer und PDF-Rasterung in separatem zeitbegrenztem Prozess, GUI-Thread nur noch für gerenderte Bilder, schnelle Wechsel ohne veraltete Anzeige und Abbruch beim Schließen. Fehler einer einzelnen Vorschau blockieren nicht mehr den Hauptprozess; bestehender nativer Rasterviewer und Dokumentausgabe bleiben erhalten.

- Server-Kunden: originales Ansprechpartnerregister für aktive Geschäftskunden mit zentraler Suche, Anlegen, Bearbeiten und Löschen. Exakte Firmen-/Kundenbindung, Revisions- und Rechteprüfung, idempotente Befehle und Schutz vor veralteten Antworten. Historische Kontakte werden ohne verifizierte Zuordnung nicht automatisch importiert.
- Server-Oberfläche: optional getrennte native Finanz-/Dokumentenansichten mit gemeinsamer autorisierter Datenquelle, Scoped-Einstellung, Original-Ribbon, Suche und Sidebar. Dokumente enthält tatsächlich verfügbare zentrale Vorgänge; die noch nicht angebundene Finanzdomäne bleibt ausdrücklich leer und ihre Aktionen gesperrt.
- Zentrale neue Standardvorlagen verwenden den modernen einheitlichen Titel- und horizontalen Positions-Tabellenstil. Bereits gespeicherte Designrevisionen bleiben erhalten.

- Server-Finanzen: aus intern bestätigtem Auftrag kann ein zentraler Rechnungsentwurf mit Leistungszeitraum, Zahlungsziel, Gesamtrabatt und exakt berechneten Steuergruppen im normalen Dokumenteditor angelegt und bearbeitet werden. Kombinierte Auftragsansicht und getrennte Finanzansicht verwenden den tatsächlichen revidierten Datenstand. Unverbindliche ReportLab-Vorschau und technische Preflight-Prüfung; keine Ausgabe, Zahlung, Buchung oder Nummernvergabe.
- Server-Kunden: native Zusatzfelder für Kunden- und Firmenstammdaten; zentrale revisionsgebundene Konfiguration und atomare Speicherung. Der vollständige native Daten-Designer ist noch anzubinden; keine automatische Übernahme historischer Konfigurationen.

- Dokumenteditor (lokal): freie Empfängerdaten direkt als neuen Kunden speichern. Eingegebene oder importierte Kundennummer wird durch transaktionssicher nächste freie Nummer ersetzt, Identität und Vorschau aktualisiert; bestehende Kunden bleiben geschützt.

- Server-Finanzen: eigenständige zentrale Rechnungsentwürfe auch ohne vorherigen bestätigten Auftrag über dieselbe native Dokumentaktion und denselben Editor. Geprüfte Katalog-/Kunden-/Firmenrevisionen, gemeinsame Dezimal-Livevorschau, korrekte Finanz-/Auftragsansichten, PDF/Preflight. Keine künstlichen Auftragsdatensätze oder verbindliche Ausgabe, Buchungen und Zahlungen.
- Server-Einstellungen → Daten: die vorhandene native Zusatzfeld-Konfiguration ist für die unterstützten Kunden-/Firmenfelder verfügbar, inklusive Ribbon/Sidebar, Berechtigungsprüfung, Konflikt- und Wiederholschutz. Nicht angebundene Bereiche und destruktive Funktionen gesperrt.

- Server-Kunden: automatische Kundennummernvergabe mit atomar geschützten historischen Reservierungen und expliziter Neuanlage im nativen Kundenregister und Dokumenteditor. Eingegebene Alt-Nummer/ID wird nicht übernommen; Wiederholung und Parallelzugriff erzeugen keine Doppelvergabe. Historische Nummern aus zuvor importierten Profilen benötigen eine separat geprüfte administrative Reservierung.
- Zentrale eigenständige Rechnungsentwürfe: freie Positionen, individuelle Brutto-Einzelpreise und Steuersätze, Positionsnachlässe in Euro oder Prozent sowie Gesamtrabatt auf die verbleibende Basis. Exakte gemeinsame Dezimalrechnung, klare getrennte Beträge und unverbindliche PDF-Vorschau. Eingefrorene Folge-Rechnungen bleiben unverändert, keine verbindliche Ausstellung.

- Kunden im Servermodus: Archivieren/Wiederherstellen mit gleicher Identitaet und historisch reservierter Nummer, ohne echte Loeschung. Bestehende Empfaengerdaten im nativen Bestell-/Rechnungsentwurf revisionsgesichert bearbeiten und erste Kunden aus einer leeren Firma anlegen.
- Zentrale Rechnungen: rein technischer geschlossener Archiv-Kandidat mit atomarer Nummernreservierung, unveraenderlichem PDF-/Vorlagen-/Issuer-Snapshot, Rollback und exaktem Replay. Nicht zur Zahlung, keine aktive verbindliche Ausgabe, keine Legal- oder Produktionsfreigabe.
- Native zentrale Belegentwuerfe akzeptieren gueltige deutsche und ISO-Datumseingaben, behalten die strenge serverseitige Datumspruefung bei.

- Datenquellenwechsel: Qt-Anwendung bleibt aktiv, Serveranfragen und Rueckrufe werden vor geordnetem Fensterabbau abgeschlossen; kein weiterer Prozessstart fuer den Betriebswechsel.
- Zentrale Folge-Rechnungsarchivierung: geschlossene technische Kandidaten mit genauem eingefrorenem Auftragsbezug, gemeinsamer atomarer Nummernvergabe und unveraenderlichen PDF-Fassungen; keine verbindliche Freigabe.
- Kommunikation (Server): Anhaenge aus der nativen INBOX-Vorschau explizit herunterladen, mit gepruefter Anbieter-/Nachrichten-/Inhaltsidentitaet; keine lokale Mailfallback-Ausfuehrung und kein automatisches Oeffnen.
- WWS (Server): originale Lagerort-Splitview mit zentraler Pflege von Typ, Adress-, Kontakt- und Notizdaten; Revisionsschutz und unveraenderter Warenbestand.

- WWS/Einkauf im Servermodus: originale Einkaufsdialoge und Bestelluebersicht fuer echte zentrale Entwuerfe, exakte Lieferanten-/Artikelrevisionen und Dezimalberechnung. Keine Bestellung versandt oder Buchung erzeugt.
- Firma & Logo im Servermodus: originaler Mailkonten-Untertab fuer sichtbare revisionsgebundene zentrale Konten, keine lokale Zugangsdaten-Abfrage.

- Kommunikation (Server): echte Mailordner ueber die native Seitenleiste aktualisieren und lesend durchsehen. Neueste 50 Nachrichten je gewaehltem Ordner, Scope/Providerrevision/UIDVALIDITY, getrennte Cache-Epochen; keine Ordner-Mutation.

- Einkaufsentwuerfe intern bestaetigen: interne EK-INT-Referenz, unveraenderlicher Lieferanten-/Artikel-/Preisstand und read-only Ansicht; keine echte Bestellung, kein Lagerzugang.
- Verifizierter Anhangdownload jetzt auch fuer andere zentrale Mailordner.
- Administration: echte erweiterte Modulstatistiken mit Rechte- und Scope-Pruefung, alte Antwortform kompatibel.

- Kassenverwaltung (Server): erste optionale zentrale Wechselgeldprofil-Konfiguration im Originalpanel, exakte Stueckelung und Centwerte, revisionsgesicherte Speicherung, Archiv statt Loeschung. Keine operative Kasse oder Geldbuchung.
- Server-Domaenenabgleich: explizite Klassifikation registrierter aktiver, optionaler und Staging-Schematabellen; historische Migration bleibt separat.

- Personal im Servermodus: vorhandener nativer Mitarbeiterregister-Pilot fuer freigegebene Grundstammdaten, keine Gehalts-/Bank-/Arbeitszeitdaten, keine automatische Migration.
- Geschlossener technischer zentraler Kassenlebenszyklus-Kandidat: exakte Centwerte, Stueckelungszaehlung, unveraenderliche Ereigniskette, Revision und Rollback; keinerlei operative Freigabe.

- Verträge (Server): native Anlage/Bearbeitung/Darstellung von Dienstleistungs- und eigenen Vertragsentwuerfen im normalen Auftrag, Kunden-/Firmendaten, Vertragsangaben und Klauseln. Keine verbindliche Ausgabe, offizielle Nummer oder Rechtsannahme.

- Serverentwicklung: Reiseplanungsentwuerfe in der bestehenden Auftragsansicht mit automatisch berechneten Naechten und Zusatzleistungen; erweiterte Administration und PDF-Fachschicht fuer nicht verbindliche zentrale Vertragsentwuerfe. Noch keine verbindliche Ausgabe, Buchung oder Zahlungsabwicklung.

- Zentrale Vertragsvorschau in der bestehenden Auftragsansicht, mit sichtbarem Entwurfswasserzeichen; automatischer aggregierter Nummernhistorien-Vorabcheck fuer die manuelle Staging-Migration, ohne Nummernvergabe oder Datenaktivierung.

- Technische Vorbereitung fuer die spaetere verlustfreie Nummernkreisuebernahme: Originalformate fuer fortlaufende und datumsbasierte Zaehler, explizite Zuordnung und Kollisionspruefung im Staging. Keine Aktivierung oder Nummernvergabe.

- Native zentrale Reiseplanungsvorschau inklusive Alternativen, Zusatzleistungen und unverbindlicher Gesamtkalkulation; interne private Mailzuordnung aus der bestehenden Aerion-Oberflaeche. Kassen-Vorbereitung und centgenaue Warenkorb-Fachberechnung ohne Buchung.

- Privater zentraler Kassenentwurf mit explizitem Laden/Speichern und revisionssicherer Wiederholung; geschlossener centgenauer Rechnungsabgleichskandidat (keine echten Buchungen/Zahlungen).
- Lokale Kreditoren-Erfassung optisch und fachlich getrennt, eigene ReportLab-Designvorlage, Lieferantenpicker und Originalbelegattribute; Lieferung und Leistung auch in alten Standardprofilen unter Allgemein.
- Kunden und Firmen als verknuepfte Lieferanten, Eigenschaften an der Quelle synchronisiert, Loeschen hebt nur Freigabe auf. AeroUI-Arbeitsbereichsfehler und Formularwarnung behoben.

- Eingangsrechnung-Druckbild aus der normalen kompakten Rechnungs-Systemvorlage abgeleitet, identische Schrift-/Tabellenoptik und Briefkopf; nur kreditorenspezifische Daten und Hinweise weichen ab. Haupttab-Reihenfolge Server/Lokal erneut abgeglichen.

- Native zentrale Kreditoren-Entwuerfe mit direkter oder typisierter Kunden-/Firmen-Lieferantenauswahl; kompakte zentrale Rechnungsvorschau inklusive Originalbelegdaten und Entwurfskennzeichnung. Keine Buchung oder Zahlung.
- Zentrale Lieferantenreferenzen im Originalregister bearbeiten und gezielt entfreigeben; die veroeffentlichten 0.3.3-Clients behalten beim Speichern die neuen Rollenmerkmale. Zentrale Reiseanbieterlisten im vorhandenen Dokumenttyp-Editor und Reiseformular.

- Geschlossener technischer Kassen-Checkout-Kandidat mit exakten Warenkorb-/Registerrevisionen, Cent-Rechenregeln, Bar-/Karten-/Split-/Kauf-auf-Rechnung-Planung, separatem Trinkgeld und Rueckgeld sowie atomarer synthetischer Evidenz. Keine echte Zahlung, Buchung, Lagerbewegung oder TSE-Ausgabe; Runtime-Zugriff gesperrt.

- Zentrale Einkaufsvorgaenge im Original-WWS-Picker auch mit freigegebenen Kunden und Firmen als eindeutige Lieferantenquellen; aktuelle Quellenrevision und Ursprungsdaten gesichert, keine Doppelanlage. Typisierte Entwuerfe noch ohne verbindliche Bestellung oder Wareneingang.
- Vorlagenprotokoll mit alten signierten 0.3.3-Clients kompatibel: vier alte Typcodes ohne neuen Header, erweiterte Vertrags-/Reise-/Kreditorenbindungen explizit ausgehandelt, kein stilles Downgrade oder Ueberschreiben neuer Vorlagen. Administration zeigt weitere autorisierte Funktionsstatus ohne private Zaehler.

- In der bestehenden Aerion-Ribbonaktion zwischen interner privater Mailverknuepfung und tatsaechlicher oeffentlicher PDF-Anlage im zentralen unbestaetigten Auftragsentwurf waehlen; exakte Vorschau, ausdrueckliche Bestaetigung, gekennzeichnet entfernte Links und MIME-Inhalte, revisionssichere Wiederholung. Keine automatische Ausgabe oder Mail.

- Native zentrale Kassen-Shortcutprofile (vorhandene 12 Aktions-IDs, benannte Profile und aktives Profil) im unveraenderten Kassenverwaltungs-Ribbon; revisionssichere Konfiguration ohne echte Kassenaktion.

- Originale Eingangsrechnungs-PDFs explizit ueber den vorhandenen Anlagen-Dialog als unveraenderlichen revisionsgebundenen Nachweis erfassen und geprueft herunterladen; historische Ursprungsrevision bleibt sichtbar. Keine automatische Dokumentzusammenfuehrung, Finanzbuchung oder Zahlung.

- Native zentrale WWS-Umlagerung im bisherigen Dialog mit exakten Artikel-/Quell-/Zielrevisionen, expliziter Bestaetigung, Schutz reservierter Mengen und idempotenter Wiederholung nach unklarem Empfang. Nur mit Lagerrechten; kein unbeabsichtigter Warenbewegungstest an realen Daten.

- Aktives zentrales Kassen-Shortcutprofil steuert sechs sichere Funktionen im ungebuchten Warenkorb; bei Firmenwechsel, Sperre oder nicht aktiver Kasse werden die Tasten deaktiviert. Finanzwirksame Aktionen bleiben gesperrt.

- Auch typisierte zentrale Einkaufsentwuerfe koennen im bestehenden WWS-Ablauf intern (nicht verbindlich) bestaetigt werden, mit exakt eingefrorener Quellart, Identitaet, Revision und autoritativer Adresse. Altclients behalten das urspruengliche Format; keine reale Bestellung oder Warenbewegung.

- Private zentrale ungesendete Text-Mailentwuerfe im bestehenden Aerion-Verfassen-Fenster und eigenen Sidebar-Ordner, mit ausdruecklichem Speichern/Bearbeiten/Loeschen, exakter Absender-/Benutzer-/Firmenidentitaet, revisionssicherer privater Ablage. Keine echten Provideraufrufe und kein Versand.

- Zentrale Inventur im vorhandenen nativen Dialog als ausdruecklich nichtbuchende Differenzvorschau. Ist-Mengen bewusst leer, echte Null und Teilzaehlung erfasst, aktuelle Artikel-/Bewegungsrevisionen und reservierte Bestandsmengen beruecksichtigt, veraltete Vorschau abgewiesen. Keine Lagerbuchung.

- Aus exakt gespeichertem zentralem Reiseplan ueber den normalen Neuer-Auftrag-Ablauf einen nichtbindenden, untergeordneten Reisevertragsentwurf vorbereiten. Fehlende Angaben, eindeutige Hotelalternative, Preisbasis, Quellrevision und historische unveraenderliche Planungsdetails; keine Ausgabe, Zahlung oder Buchung.
- Kompatibilitaetspatch fuer aeltere Sortware-Versionen auf SQLite V11 (weiterhin V8) aktualisiert, in compatibility/sqlite_v11 organisiert und lokal an Sortware1/2/3 getestet. Alte V8-Programmpfade werden bei zukuenftigen signierten Updates nur bei exaktem historischem Hash entfernt. Keine reale Datenbankmigration.

- Originale Ribbon-Aktion Workflow zeigt die fehlenden Angaben des zentralen Reiseplans und verwendet dieselbe gepruefte, untergeordnete nichtbindende Reisevertragsentwurf-Erstellung wie Neuer Auftrag; vorhandener Entwurf wird ausgewaehlt statt doppelt angelegt.

- Geschlossene technische Kassenbeleg-Vorbereitung bindet Warenkorb, Zahlplan, Registerkopf und verfuegbare Artikel-/Reservierungsrevisionen atomar an unveraenderliche Receipt-/Bestandssnapshots. Kein verbindlicher Beleg, keine Zahlung, Lagerbuchung, Nummer oder TSE; Runtime gesperrt.

- Nichtbuchende zentrale Wareneingangsvorschau im bestehenden WWS-Abgleichdialog, exaktes intern bestaetigtes Einkaufs-Snapshot mit expliziten vorgeschlagenen Teilmengen je Position, aktuelle Artikel-/Quellenrevision und Lagerort. Tatsachlich erhaltene Mengen bleiben unbekannt bis zur spaeteren verbindlichen Erfassung; keine Lagerbuchung.

- Separater standardmaessig ausgeschalteter zentraler Textmail-Versandpilot im vorhandenen Aerion-Verfassen-Fenster. Exakte aktive Absenderrevision, ein To-Empfaenger, sichtbare vollstaendige Vorschau, ausdrueckliche Bestaetigung, unveraenderliche private Quittung und kein automatischer erneuter Versand bei unbekanntem Ergebnis. Ausschliesslich simulierte Provider-Tests.

- Native unverbindliche Kassen-Zahlartenvorschau fuer exakten gespeicherten privaten Warenkorb: Bar/Karte/Teilzahlung/Kauf-auf-Rechnung-Rechenvorschau, Cent- und Steuerwerte, hypothetisches Rueckgeld und getrenntes Trinkgeld. Keine Kassenschublade, Zahlungsanbieter, Kreditfreigabe, Belegnummer oder TSE.

- Aus untergeordnetem Reisevertragsentwurf ueber vorhandenes Neuer Dokument eine normale unverbindliche Rechnung vorbereiten; Empfaenger und Ursprungsrevision fest verbunden, Positionen und Steuern ausdruecklich eingeben, keine Schaetzung als tatsaechlicher Rechnungsbetrag. Bearbeiten, Auswahl und Wiederholung revisionssicher; keine Ausgabe oder Zahlung.
