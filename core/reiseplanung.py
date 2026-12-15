"""Editable defaults for customer-facing travel proposals (order and document)."""
def reiseplanung_cfg():
    tabs = [dict(titel='Allgemein', bereiche=['kopf', 'empfaenger']),
            dict(titel='Reisedaten', bereiche=[]),
            dict(titel='Hotelangebot', bereiche=[]),
            dict(titel='Preis & Reisezeit', bereiche=[]),
            dict(titel='Leistungen', bereiche=[]),
            dict(titel='Weitere Details', bereiche=[]),
            dict(titel='Zusatzleistungen', bereiche=[]),
            dict(titel='Reiseablauf & Hinweise', bereiche=['bemerkung'])]
    fields = []
    def field(key, label, typ, tab, **kw):
        fields.append(dict(key=key, label=label, typ=typ, tab=tab, **kw))
    for key, label, typ in [('ziel','Reiseziel','Text'), ('beginn','Standard-Anreise','Datum'),
                            ('ende','Standard-Abreise','Datum'), ('reisende','Standard-Reisende / Zimmer','Text'),
                            ('budget','Budget / Wünsche','Mehrzeilig')]:
        field('reise.'+key, label, typ, 'Reisedaten')
    from core.reiseoptionen import hotel_felder
    from core.reiseoptionen import _hotel_tab_mapping
    optionen = {
        'waehrung': 'EUR,USD,GBP,CHF,CZK',
        'preis_typ': 'Gesamtpreis,Preis pro Nacht,Preis pro Person,Referenzpreis',
        'verpflegung': 'Ohne Verpflegung,Frühstück,Halbpension,Vollpension,All Inclusive',
        'verfuegbarkeit': 'Unverbindlich / beim Anbieter prüfen,Verfügbar laut Angebot,Nur auf Anfrage,Ausverkauft / nicht verfügbar',
    }
    mapping = _hotel_tab_mapping()
    for key, label, typ in hotel_felder():
        extra = {}
        if key in optionen:
            extra['optionen'] = optionen[key]
        field(f'hotel1.{key}', label, typ, mapping.get(key, 'Hotelangebot'), **extra)
    field('reise.gesamt_hotel_nr', 'Hoteloption für Gesamtsumme (Nr. aus Hotelvergleich)', 'Text', 'Reisedaten')
    field('reise.gesamtpreis', 'Gesamtpreis der Reise (manuell, optional)', 'Text', 'Reisedaten')
    from core.reisezusatzleistungen import standard_leistungsfelder
    fields.extend(standard_leistungsfelder())
    field('reise.ablauf', 'Reiseablauf (tageweise)', 'Mehrzeilig', 'Reiseablauf & Hinweise')
    field('reise.anreise', 'An- und Abreise / Transfers', 'Mehrzeilig', 'Reiseablauf & Hinweise')
    field('reise.empfehlung', 'Angebotsvergleich / Empfehlung', 'Mehrzeilig', 'Reiseablauf & Hinweise')
    field('reise.hinweise', 'Allgemeine Hinweise', 'Mehrzeilig', 'Reiseablauf & Hinweise',
          standard='Unverbindliche Reiseplanung. Preise und Verfügbarkeit sind für den gewünschten Reisezeitraum vor Buchung zu bestätigen. Es wurde keine Buchung ausgelöst.')
    cfg = dict(reiseoptionen_version=8, reiseplanung_aktiv=True, system=True, intern=False, word_layout='reiseplanung', pdf_engine='reportlab',
                pdf_titel='Ihre Reiseplanung', intro_text='Ihre persönlichen Reiseoptionen im Überblick.',
                zahlung='keine', bon_druck=False, preise_anzeigen=False, status_neu='ausgestellt',
                email_rueckmeldung_aktiv=True, email_rueckmeldung_antwortadresse='',
                formular_empfaenger=True, formular_tabs=tabs, formular_felder=fields,
                auftrag_kopffelder={'ausgabe': True, 'inhalt': False, 'intervall': False, 'abrechnungstag': False})
    from core.reisevertrag_formular import ergaenze_vertragsformular
    ergaenze_vertragsformular(cfg)
    return cfg
