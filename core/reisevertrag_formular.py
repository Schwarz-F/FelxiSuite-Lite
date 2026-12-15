"""Gemeinsame Vertragsfelder für Reiseplanung, Typeditor und Vorschau."""

TAB = 'Reisedaten'
_ALTER_TAB = 'Vertragsabschluss'
UNVERBINDLICH = 'Unverbindliche Reiseplanung'
VERBINDLICH = 'Verbindliches Reiseangebot'
KEINE = 'Keine Vorauszahlung'
VOLL = 'Vollzahlung'
PROZENT = 'Teilzahlung in Prozent'
BETRAG = 'Teilzahlung als Festbetrag'


def vertragsfelder():
    aktiv = {'feld': 'vertrag.modus', 'werte': [VERBINDLICH]}
    voraus = {'feld': 'vertrag.vorauszahlung', 'werte': [VOLL, PROZENT, BETRAG]}
    return [
        dict(key='vertrag.modus', label='Angebotsart', typ='Auswahl', tab=TAB,
             optionen=f'{UNVERBINDLICH},{VERBINDLICH}', standard=UNVERBINDLICH),
        dict(key='vertrag.leistung', label='Verbindliche Reiseleistungen und Bedingungen',
             typ='Mehrzeilig', tab=TAB, sichtbar_wenn=aktiv),
        dict(key='vertrag.preis', label='Verbindlicher Gesamtpreis', typ='Betrag',
             tab=TAB, sichtbar_wenn=aktiv),
        dict(key='vertrag.waehrung', label='Währung', typ='Auswahl', tab=TAB,
             optionen='EUR,USD,GBP,CHF,CZK', standard='EUR', sichtbar_wenn=aktiv),
        dict(key='vertrag.gueltig_bis', label='Angebot gültig bis einschließlich',
             typ='Datum', tab=TAB, sichtbar_wenn=aktiv),
        dict(key='vertrag.vorauszahlung', label='Vorauszahlung', typ='Auswahl', tab=TAB,
             optionen=f'{KEINE},{VOLL},{PROZENT},{BETRAG}', standard=KEINE,
             sichtbar_wenn=aktiv),
        dict(key='vertrag.anteil', label='Teilzahlung in Prozent', typ='Zahl', tab=TAB,
             sichtbar_wenn={'feld': 'vertrag.vorauszahlung', 'werte': [PROZENT]}),
        dict(key='vertrag.festbetrag', label='Teilzahlung als Festbetrag', typ='Betrag', tab=TAB,
             sichtbar_wenn={'feld': 'vertrag.vorauszahlung', 'werte': [BETRAG]}),
        dict(key='vertrag.zahlungsfrist', label='Vorauszahlung fällig innerhalb von Tagen nach Annahme',
             typ='Zahl', tab=TAB, standard='7', sichtbar_wenn=voraus),
    ]


def ergaenze_vertragsformular(cfg):
    if cfg.get('word_layout') != 'reiseplanung' or cfg.get('_reisevertrag_formular_v2'):
        return False
    tabs, felder = cfg.get('formular_tabs'), cfg.get('formular_felder')
    if not isinstance(tabs, list) or not isinstance(felder, list):
        return False
    standard = vertragsfelder()
    vertragskeys = {feld['key'] for feld in standard}
    if not cfg.get('_reisevertrag_formular_v1'):
        keys = {feld.get('key') for feld in felder if isinstance(feld, dict)}
        felder.extend(feld for feld in standard if feld['key'] not in keys)
    for feld in felder:
        if isinstance(feld, dict) and feld.get('key') in vertragskeys:
            feld['tab'] = TAB
    if (any(feld.get('tab') == TAB for feld in felder if isinstance(feld, dict))
            and not any(tab.get('titel') == TAB for tab in tabs if isinstance(tab, dict))):
        tabs.append({'titel': TAB, 'bereiche': []})
    from core.formular_element_regeln import startregeln
    regeln = startregeln(cfg)
    if not cfg.get('_reisevertrag_formular_v1'):
        ziele = {regel.get('ziel') for regel in regeln}
        for key in ('anteil', 'festbetrag', 'zahlungsfrist'):
            ziel = f'feld:vertrag.{key}'
            if ziel not in ziele:
                regeln.append(dict(ziel=ziel, quelle='feld:vertrag.modus', vergleich='ist',
                                   wert=VERBINDLICH, modus='zeigen_wenn'))
    if (not any(feld.get('tab') == _ALTER_TAB for feld in felder if isinstance(feld, dict))
            and not any(regel.get('ziel') == f'tab:{_ALTER_TAB}' for regel in regeln)):
        for tab in tuple(tabs):
            if isinstance(tab, dict) and tab.get('titel') == _ALTER_TAB and not tab.get('bereiche'):
                tabs.remove(tab)
    cfg['formular_element_regeln'] = regeln
    cfg['_reisevertrag_formular_v1'] = True
    cfg['_reisevertrag_formular_v2'] = True
    return True
