"""Gemeinsame Synchronisierung der Dokument-/Auftragstyp-Vorlagenanzeige.

Der Helfer verwendet die vorhandenen Widgets der beiden Editor-Panels;
Persistenz, Auswahl und die öffentlichen Panel-Methoden bleiben gleich.
"""


def formular_vorlage_synchronisieren(panel):
    vorlage, engine = panel.vorlagen_selector.auswahl()
    felder = panel.formular_designer.set_registrierte_vorlage(vorlage, engine)
    ist_word = engine == "word"
    from core.dokument_ausgabe_regeln import ausgabetyp_erlaubt
    # Im Dokumenttyp-/Auftragstypeditor wird die feste Word-Ausgabe
    # unmittelbar mit der Live-Vorschau und den Standardfeldern verknüpft.
    from core.formular_element_regeln import element_zustand, regelkontext
    cfg = {'pdf_engine': engine,
           'bon_only': getattr(getattr(panel, 'ausgabe_art', None), 'currentData',
                               lambda: None)() == 'bon'}
    allowed = ausgabetyp_erlaubt(cfg)
    regeln = getattr(panel.formular_designer, '_element_regeln', [])
    kontext = regelkontext(cfg)
    vorwahl_sichtbar, vorwahl_aktiv = element_zustand(
        regeln, 'ausgabevorwahl', kontext, aktiv=allowed)
    word_sichtbar, word_aktiv = element_zustand(
        regeln, 'word_platzhalter', kontext,
        sichtbar=ist_word and not cfg['bon_only'],
        aktiv=ist_word and not cfg['bon_only'])
    for field_name in ('ne_ausgabe', 'art_ne_ausgabe'):
        combo = getattr(panel, field_name, None)
        if combo is not None:
            # Die Auswahl kann zwischenzeitlich durch die Ausgabetyp-
            # Verwaltung erweitert worden sein, bestehenden Wert erhalten.
            from core.dokument_ausgabe_regeln import format_vorwahlen
            current = combo.currentText()
            for item in format_vorwahlen():
                if combo.findText(item) < 0:
                    combo.addItem(item)
            if current and combo.findText(current) >= 0:
                combo.setCurrentText(current)
            combo.setVisible(vorwahl_sichtbar)
            combo.setEnabled(vorwahl_aktiv and allowed)
            combo.setToolTip(('Ausgabetypen sind nur bei ReportLab-Vorlagen auswählbar.'
                              if not allowed else 'Ausgabe beim Erstellen vorbelegen.'))
    panel.b_wordvariablen.setVisible(word_sichtbar)
    panel.b_wordvariablen.setEnabled(word_aktiv and ist_word)
    panel.reportlab_feldinfo.setVisible(not ist_word and not cfg['bon_only'])
    panel.reportlab_feldinfo.setText(
        "Automatisch erkannte ReportLab-Variablen: " +
        (", ".join(f"{key} ({typ})" for key, typ in felder.items())
         if felder else "Keine eigenen Felder (Systemfelder automatisch)."))
