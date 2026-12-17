# FelxiSuite Lite 0.3.1 · 17.12.2026

## Oberfläche
- Startbildschirm: „Sortware“ als Titel, „Arbeitsumgebung“ darunter.
- Belegliste: Beim Sortieren bleiben die Spaltenbreiten erhalten. Auf eine geänderte Fensterbreite reagiert die Tabelle weiterhin.
- Formulare: Beim Neuaufbau werden von Qt bereits gelöschte Zeilen ignoriert.

## Dokumente
- ReportLab Designer: Bearbeiter ist im Standard-Briefkopf sichtbar und als dynamisches Feld einfügbar, umbenennbar, verschiebbar und entfernbar. Der Export respektiert das gewählte Layout. Eigene Vorlagen werden nicht überschrieben.
- Die ZUGFeRD-Vorlage behält die BIC des im Rechnungs-XML gewählten Kontos.
- Rechnungsentwürfe per E-Mail nutzen bei fehlendem Belegkonto die gespeicherte Firmenbankverbindung, sofern keine andere Zahlungsart ausdrücklich gewählt wurde.

## Updates
- Die Releaseverwaltung kann einen hinterlegten Windows-Signierschlüssel oder einen ausgewählten Ed25519-PEM-Schlüssel verwenden. Quellen- und Update-ZIP werden weiterhin signiert.
- Die Releaseverwaltung übernimmt dieses Changelog automatisch in die Release-Notizen.
- Für Updates auf weiteren Rechnern muss der passende öffentliche Prüfschlüssel vorab aus einer vertrauenswürdigen Quelle hinterlegt sein.
