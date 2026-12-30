"""System-Stammdatenfelder und bearbeitbare Metadaten an einer Stelle.

Systemschlüssel sind Teil des Datenmodells und dürfen nie umbenannt oder
entfernt werden. Zusatzfelder werden im selben Designer angezeigt und in
den bereits vorhandenen ``formular_werte`` der Datensätze gespeichert.
"""
from copy import deepcopy

# (Schlüssel, Anzeigename, Registerkarte, Datentyp). Entspricht bestehenden
# Datenfeldern in Kunden-, Firmen-, Personal- und Artikelmodulen.
_FELDER = {
    'kunden': [
        ('kundennr','Kundennummer','Stammdaten','Text'), ('kundentyp','Kundentyp','Stammdaten','Auswahl'),
        ('name','Name / Empfänger','Stammdaten','Text'), ('name2','Namenszusatz','Stammdaten','Text'),
        ('unternehmen_profil','Zugeordnetes Unternehmen','Stammdaten','Text'),
        ('strasse','Straße, Hausnummer','Adresse','Text'), ('plz','Postleitzahl','Adresse','Text'),
        ('ort','Ort','Adresse','Text'), ('land','Land','Adresse','Text'),
        ('adresszusatz','Adresszusatz','Adresse','Text'),
        ('anrede','Anrede','Kontakt','Text'), ('ansprechpartner','Ansprechpartner','Kontakt','Text'),
        ('email','E-Mail','Kontakt','Text'), ('telefon','Telefon','Kontakt','Text'),
        ('ustid','USt-IdNr.','Kontakt','Text'), ('iban','IBAN','Bankdaten','Text'),
        ('bic','BIC','Bankdaten','Text'), ('bankname','Bankname','Bankdaten','Text'),
        ('mandatsreferenz','Mandatsreferenz','Bankdaten','Text'),
        ('zahlungsziel','Zahlungsziel','Konditionen','Zahl'), ('skonto','Skonto','Konditionen','Zahl'),
        ('kreditlimit','Kreditlimit','Konditionen','Betrag'),
        ('rabattgruppe','Rabattgruppe','Konditionen','Text'), ('preisliste','Preisliste','Konditionen','Text'),
        ('kauf_auf_rechnung','Kauf auf Rechnung','Konditionen','Ja/Nein'),
        ('sepa_mandat','SEPA-Mandat','Konditionen','Ja/Nein'),
        ('lieferadresse','Lieferanschrift','Adresse','Mehrzeilig'),
        ('notiz','Notiz','Weitere Angaben','Mehrzeilig'),
        ('archiviert','Archiviert','Weitere Angaben','Ja/Nein'),
        ('kann_als_lieferant','Kann auch als Lieferant ausgewählt werden','Stammdaten','Ja/Nein'),
        ('logo_pfad','Logo','Weitere Angaben','Text'),
        ('unternehmensuebergreifend','Unternehmensübergreifend','Stammdaten','Ja/Nein'),
        ('lieferadresse_abweichend','Abweichende Lieferadresse','Adresse','Ja/Nein'),
        ('adresse_zeilen','Adresszeilen','Adresse','Mehrzeilig'),
        ('notiz_eintraege','Notizhistorie','Weitere Angaben','Mehrzeilig'),
        ('dateien','Dokumentanhänge','Weitere Angaben','Mehrzeilig'),
        ('mandat_datei','Mandatsdatei','Bankdaten','Text'),
    ],
    'firmen': [
        ('profil_name','Profilname','Stammdaten','Text'),
        ('name','Firmenname','Stammdaten','Text'),
        ('adresse_zeilen','Anschrift','Adresse','Mehrzeilig'),
        ('kontakt','Kontakt','Kontakt','Text'),
        ('telefon','Telefon','Kontakt','Text'), ('email','E-Mail','Kontakt','Text'),
        ('ustid','USt-IdNr.','Steuern','Text'),
        ('konten','Bankkonten','Bankdaten','Mehrzeilig'),
        ('logo_b64','Firmenlogo','Stammdaten','Text'),
        ('logo_ext','Logo-Dateityp','Stammdaten','Text'),
        ('kann_als_lieferant','Kann auch als Lieferant ausgewählt werden','Stammdaten','Ja/Nein'),
    ],
    'lieferanten': [
        ('lieferantennr','Lieferantennummer','Stammdaten','Text'),
        ('name','Name / Firma','Stammdaten','Text'),
        ('ansprechpartner','Ansprechpartner','Kontakt','Text'),
        ('strasse','Straße','Adresse','Text'), ('plz','PLZ','Adresse','Text'),
        ('ort','Ort','Adresse','Text'), ('land','Land','Adresse','Text'),
        ('telefon','Telefon','Kontakt','Text'), ('email','E-Mail','Kontakt','Text'),
        ('web','Webseite','Kontakt','Text'), ('ust_id','USt-ID','Steuern','Text'),
        ('zahlungsziel_tage','Zahlungsziel (Tage)','Konditionen','Zahl'),
        ('skonto_prozent','Skonto (%)','Konditionen','Zahl'),
        ('skonto_tage','Skontofrist','Konditionen','Zahl'),
        ('lieferkonditionen','Lieferbedingungen','Konditionen','Mehrzeilig'),
        ('notizen','Notizen','Stammdaten','Mehrzeilig'),
        ('status','Status','Stammdaten','Text'),
    ],
    'personal': [
        ('persnr','Personalnummer','Persönlich','Text'), ('name','Vollständiger Name','Persönlich','Text'),
        ('anrede','Anrede','Persönlich','Text'), ('vorname','Vorname','Persönlich','Text'),
        ('nachname','Nachname','Persönlich','Text'), ('geburtsdatum','Geburtsdatum','Persönlich','Datum'),
        ('telefon','Telefon','Persönlich','Text'), ('aktiv','Aktiv','Beschäftigung','Ja/Nein'),
        ('eintritt','Eintritt','Beschäftigung','Datum'), ('austritt','Austritt','Beschäftigung','Datum'),
        ('position','Position','Beschäftigung','Text'), ('abteilung','Abteilung','Beschäftigung','Text'),
        ('arbeitszeitmodell','Arbeitszeitmodell','Beschäftigung','Text'),
        ('urlaubsanspruch','Urlaubsanspruch','Beschäftigung','Zahl'),
        ('steuer_id','Steuer-ID','Steuern','Text'), ('steuerklasse','Steuerklasse','Steuern','Zahl'),
        ('steuerfaktor','Steuerfaktor','Steuern','Zahl'), ('kinderfreibetraege','Kinderfreibeträge','Steuern','Zahl'),
        ('kirchensteuer','Kirchensteuer','Steuern','Text'), ('bundesland','Bundesland','Steuern','Text'),
        ('elstam_freibetrag','ELStAM-Freibetrag','Steuern','Betrag'),
        ('sv_nr','Sozialversicherungsnummer','Sozialversicherung','Text'),
        ('krankenkasse','Krankenkasse','Sozialversicherung','Text'),
        ('krankenkasse_zusatzbeitrag','Krankenkassen-Zusatzbeitrag','Sozialversicherung','Zahl'),
        ('beitragsgruppe','Beitragsgruppe','Sozialversicherung','Text'),
        ('personengruppe','Personengruppe','Sozialversicherung','Text'),
        ('iban','IBAN','Bankdaten','Text'), ('bic','BIC','Bankdaten','Text'),
        ('bankname','Bankname','Bankdaten','Text'),
        ('bg_name','Berufsgenossenschaft','Berufsgenossenschaft','Text'),
        ('bg_betriebsnummer','BG-Betriebsnummer','Berufsgenossenschaft','Text'),
        ('kug_auszahlung','KUG-Auszahlung','Entgelt & DATEV','Betrag'),
        ('notizen','Notizen','Notizen & Zugang','Mehrzeilig'),
    ],
    'artikel': [
        ('artikelnr','Artikelnummer','Stammdaten','Text'), ('name','Bezeichnung','Stammdaten','Text'),
        ('ean','EAN / Barcode','Stammdaten','Text'), ('warengruppe','Warengruppe','Stammdaten','Text'),
        ('einheit','Einheit','Stammdaten','Text'), ('mwst','Steuersatz','Stammdaten','Zahl'),
        ('ek_preis','Einkaufspreis','Preise','Betrag'), ('vk_preis','Verkaufspreis','Preise','Betrag'),
        ('beschreibung','Beschreibung','Stammdaten','Mehrzeilig'),
        ('bestand','Bestand','Lager','Zahl'), ('min_bestand','Mindestbestand','Lager','Zahl'),
        ('meldebestand','Meldebestand','Lager','Zahl'), ('maximalbestand','Maximalbestand','Lager','Zahl'),
        ('stellplatz','Stellplatz','Lager','Text'), ('mhd','MHD / Charge','Lager','Text'),
        ('gewicht','Gewicht','Logistik','Zahl'), ('hs_code','Zolltarifnummer','Logistik','Text'),
        ('ursprungsland','Ursprungsland','Logistik','Text'),
        ('gefahrenklasse','Gefahrgutklasse','Logistik','Text'),
        ('pos_sichtbar','In Kasse anzeigen','Stammdaten','Ja/Nein'),
        ('steuer_umschaltbar','Verzehrortabhängiger Steuersatz','Stammdaten','Ja/Nein'),
        ('chargenpflicht','Chargenpflicht','Lager','Ja/Nein'),
        ('lieferanten','Verknüpfte Lieferanten','Lieferanten','Mehrzeilig'),
        ('bild','Artikelbild','Stammdaten','Text'),
        ('aktiv','Aktiv','Stammdaten','Ja/Nein'),
    ],
}

# Das Personalmodul definiert weitere native Entgelt- und DATEV-Felder
# zentral in MITARBEITER_STANDARD. Diese werden automatisch mitgeführt,
# damit keine manuell gepflegte zweite Teilmenge entsteht.
from core.payroll.daten import MITARBEITER_STANDARD
_known_personal = {row[0] for row in _FELDER['personal']}
for _key, _value in MITARBEITER_STANDARD.items():
    if _key in _known_personal:
        continue
    _typ = ('Ja/Nein' if isinstance(_value, bool) else
            'Betrag' if isinstance(_value, float) else
            'Zahl' if isinstance(_value, int) else 'Text')
    _FELDER['personal'].append((_key, _key.replace('_', ' ').capitalize(),
                               'Weitere Angaben', _typ))

# Strukturelle Identitäten, Bestände, Buchungen und Verknüpfungen dürfen
# nicht mit einem pauschalen Spaltenlöschbefehl geleert werden.
_GESCHUETZT = {
    'kunden': {'kundennr','name','unternehmen_profil','archiviert',
               'dateien','adresse_zeilen','notiz_eintraege','mandat_datei'},
    'firmen': {'profil_name','name','konten','logo_b64','logo_ext'},
    'lieferanten': {'lieferantennr','name','status'},
    'personal': {'persnr','name','vorname','nachname','aktiv','steuer_id','sv_nr'},
    'artikel': {'artikelnr','name','bestand','ek_preis','vk_preis','mwst','aktiv','lieferanten'},
}


# Tatsächlich vorhandene Qt-Register der Fachmasken (nicht historische
# Editor-Gruppen). Die Default-Zuordnung ist deshalb in der Vorschau sichtbar.
_ECHTE_REGISTER = {
    'kunden': ['Stammdaten','Vorgänge','Bank & SEPA','Konditionen',
               'Ansprechpartner','Notizen','Dokumente','Firma'],
    'artikel': ['Stammdaten','Lager','Lieferanten','Logistik','Historie','Inventur'],
    'personal': ['Persönlich','Beschäftigung','Steuern','Sozialversicherung',
                 'Bankdaten','Berufsgenossenschaft','Entgelt & DATEV','Notizen & Zugang'],
    'firmen': ['Stammdaten','Adresse','Kontakt','Steuern','Bankdaten'],
    'lieferanten': ['Stammdaten','Adresse','Kontakt','Steuern','Konditionen'],
}
_REGISTER_ALIASE = {
    'kunden': {'Adresse':'Stammdaten','Kontakt':'Ansprechpartner',
               'Bankdaten':'Bank & SEPA','Weitere Angaben':'Notizen'},
    'artikel': {'Preise':'Stammdaten'},
}

def native_register(ziel):
    return list(_ECHTE_REGISTER.get(ziel,[]))


def system_felder(ziel, overrides=None):
    overrides = overrides or {}
    result = []
    for key, label, tab, typ in _FELDER.get(ziel, ()):
        override = overrides.get(key) or {}
        # Bereits gespeicherte Verschiebungen haben Vorrang. Andernfalls
        # erscheinen die echten Qt-Registerkarten der Fachmaske.
        default_tab = _REGISTER_ALIASE.get(ziel,{}).get(tab,tab)
        if ziel=='kunden' and key in ('dateien','mandat_datei'):
            default_tab='Dokumente' if key=='dateien' else 'Bank & SEPA'
        # Diese bislang fest codierte Lieferantenfreigabe ist nun eine
        # reguläre konfigurierbare Ja/Nein-Verknüpfungsregel.
        default_rule = ({'ziel':'lieferanten', 'zuordnungen':{
            'name':'name','kontakt':'ansprechpartner','telefon':'telefon','email':'email', 'ustid':'ust_id'}}
            if ziel=='firmen' and key=='kann_als_lieferant' else None)
        if ziel=='kunden' and key=='kann_als_lieferant':
            default_rule={'ziel':'lieferanten','zuordnungen':{
                'name':'name','name2':'name2','strasse':'strasse','adresszusatz':'adresszusatz',
                'plz':'plz','ort':'ort','land':'land','ansprechpartner':'ansprechpartner',
                'telefon':'telefon','email':'email','ustid':'ust_id'}}
        rule = override.get('freigabe', default_rule)
        if (ziel=='firmen' and key=='kann_als_lieferant' and rule==
                {'ziel':'lieferanten','zuordnungen':{'name':'name','telefon':'telefon','email':'email','ustid':'ust_id'}}):
            # Gespeicherte exakte alte Standardregel (ohne Ansprechpartner)
            # auf dieselbe neue Standardregel aktualisieren. Eigene Regeln
            # und explizit entfernte Freigaben bleiben unveraendert.
            rule=default_rule
        result.append({
            'key': key, 'label': override.get('label', label),
            'tab': override.get('tab', default_tab), 'typ': typ,
            'modus': override.get('modus', 'beide'),
            'pflicht': False, 'standard': '', 'optionen': '',
            '_system': True, '_geschuetzt': key in _GESCHUETZT.get(ziel, set()),
            '_original_label': label,
            **({'freigabe': rule} if rule is not None or 'freigabe' in override else {}),
            **({'sichtbar_wenn': deepcopy(override['sichtbar_wenn'])}
               if 'sichtbar_wenn' in override else {}),
        })
    return result


def editor_konfiguration(ziel, cfg):
    result = deepcopy(cfg)
    system = system_felder(ziel, result.get('system_felder'))
    existing_tabs = list(result.get('tabs') or ['Eigenschaften'])
    if ziel in _ECHTE_REGISTER:
        # Die editierbaren Register basieren auf echten Fach-Tabs; alle
        # Sonder-/Benutzerregister werden angehängt.
        real = native_register(ziel)
        existing_tabs = [t for t in existing_tabs if t in real] + [t for t in real if t not in existing_tabs] + [t for t in existing_tabs
                                if t not in real and (t!='Eigenschaften' or
                                any(f.get('tab')=='Eigenschaften' for f in result.get('felder',[])))
                                and t not in _REGISTER_ALIASE.get(ziel,{})]
        if not existing_tabs: existing_tabs=['Eigenschaften']
    for f in system:
        if f['tab'] not in existing_tabs:
            existing_tabs.append(f['tab'])
    result['tabs'] = existing_tabs
    result['felder'] = system + list(result.get('felder', []))
    return result


def speicher_konfiguration(ziel, cfg):
    from core.stammdaten_eigenschaften import validiere
    clean = deepcopy(cfg)
    system = system_felder(ziel)
    allowed = {f['key']: f for f in system}
    overrides = {}
    custom = []
    for f in clean['felder']:
        if not f.get('_system'):
            if f['key'] in allowed:
                raise ValueError('Systemschlüssel dürfen nicht als neue Eigenschaft verwendet werden.')
            custom.append(f)
            continue
        original = allowed.get(f['key'])
        if original is None or f['typ'] != original['typ']:
            raise ValueError('Systemfeldschlüssel und Systemfeldtypen dürfen nicht geändert werden.')
        overrides[f['key']] = {
            'label': f['label'], 'tab': f['tab'], 'modus': f.get('modus', 'beide')}
        if 'sichtbar_wenn' in f:
            overrides[f['key']]['sichtbar_wenn'] = deepcopy(f['sichtbar_wenn'])
        if f['typ'] == 'Ja/Nein' and 'freigabe' in f:
            overrides[f['key']]['freigabe'] = deepcopy(f['freigabe'])
    clean['felder'] = custom
    clean['system_felder'] = overrides
    return validiere(clean, ziel=ziel)


def ist_geschuetzt(ziel, key):
    return key in _GESCHUETZT.get(ziel, set())


def ist_systemfeld(ziel, key):
    return any(f[0] == key for f in _FELDER.get(ziel, ()))
