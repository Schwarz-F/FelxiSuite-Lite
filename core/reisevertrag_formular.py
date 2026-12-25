"""Gemeinsame Vertragsfelder für Reiseplanung, Typeditor und Vorschau."""

TAB = 'Reisedaten'
_ALTER_TAB = 'Vertragsabschluss'
UNVERBINDLICH = 'Unverbindliche Reiseplanung'
VERBINDLICH = 'Verbindliches Reiseangebot'
KEINE = 'Keine Vorauszahlung'
VOLL = 'Vollzahlung'
PROZENT = 'Teilzahlung in Prozent'
BETRAG = 'Teilzahlung als Festbetrag'


PAUSCHAL = 'Als Pauschalreise erfassen'
SONSTIG = 'Keine Pauschalreise ausgewählt'
PAUSCHAL_ANGABEN = (
    ('veranstalter', 'Reiseveranstalter: Name, Anschrift, Telefon und E-Mail'),
    ('kontakt', 'Hilfe vor Ort und Reisemängel: Name, Anschrift, Telefon und E-Mail'),
    ('insolvenzschutz', 'Absicherer: Name, Anschrift und Kontaktdaten; ggf. zuständige Stelle'),
    ('formblatt', 'Gesetzliches Formblatt: verwendete Fassung und vorvertragliche Bereitstellung'),
    ('leistungen', 'Bestimmungsorte, Zeiträume, Nächte, Route und vereinbarte Leistungen'),
    ('preis', 'Steuern, Mehrkosten, Zahlungszeitpunkte, Restzahlung und ggf. Sicherheiten'),
    ('mindestteilnehmer', 'Mindestteilnehmerzahl und Rücktrittsfrist oder nicht vereinbart'),
    ('einreise', 'Pass, Visa, Fristen und gesundheitspolizeiliche Anforderungen'),
    ('vereinbarungen', 'Akzeptierte besondere Vorgaben, Hinweise zur Eignung und ggf. Kontakt für Minderjährige'),
    ('rechte', 'Verantwortung, Beistand, Mängelanzeige, Rücktritt, Übertragung und Beschwerde-/Streitbeilegung'),
)


def pauschalfelder():
    aktiv = {'feld': 'vertrag.modus', 'werte': [VERBINDLICH]}
    pauschal = {'feld': 'vertrag.reiseart', 'werte': [PAUSCHAL]}
    return [dict(key='vertrag.reiseart', label='Einordnung der Reise', typ='Auswahl', tab=TAB,
                 optionen=f'{SONSTIG},{PAUSCHAL}', sichtbar_wenn=aktiv),
            *[dict(key=f'vertrag.pauschal.{key}', label=label, typ='Mehrzeilig',
                   tab=TAB, sichtbar_wenn=pauschal)
              for key, label in PAUSCHAL_ANGABEN]]


def pauschalreise_angaben(werte):
    if werte.get('vertrag.reiseart') != PAUSCHAL:
        return []
    daten, fehlt = [], []
    for key, label in PAUSCHAL_ANGABEN:
        text = str(werte.get(f'vertrag.pauschal.{key}') or '').strip()
        if not text:
            fehlt.append(label)
        elif len(text) > 4000:
            raise ValueError(f'Pauschalreise: {label} darf höchstens 4000 Zeichen enthalten.')
        else:
            daten.append((label, text))
    if fehlt:
        raise ValueError('Bitte Angaben zur Pauschalreise ergänzen: ' + '; '.join(fehlt))
    return daten


def _pauschalformular(cfg, felder):
    if cfg.get('_reisevertrag_pauschal_v1'):
        return False
    keys = {feld.get('key') for feld in felder if isinstance(feld, dict)}
    neu = [feld for feld in pauschalfelder() if feld['key'] not in keys]
    felder.extend(neu)
    from core.formular_element_regeln import startregeln

    regeln = startregeln(cfg)
    ziele = {regel.get('ziel') for regel in regeln}
    for feld in neu:
        ziel = f"feld:{feld['key']}"
        if feld['key'].startswith('vertrag.pauschal.') and ziel not in ziele:
            regeln.append(dict(ziel=ziel, quelle='feld:vertrag.modus', vergleich='ist',
                               wert=VERBINDLICH, modus='zeigen_wenn'))
    cfg['formular_element_regeln'] = regeln
    cfg['_reisevertrag_pauschal_v1'] = True
    return True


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
    if cfg.get('word_layout') != 'reiseplanung':
        return False
    tabs, felder = cfg.get('formular_tabs'), cfg.get('formular_felder')
    if not isinstance(tabs, list) or not isinstance(felder, list):
        return False
    if cfg.get('_reisevertrag_formular_v2'):
        ergaenzt = _pauschalformular(cfg, felder)
        # Die frühere Pauschalreise-Erweiterung konnte einem angepassten
        # Reiseformular Felder für einen nicht vorhandenen Tab hinzufügen.
        # Nur die nachweislich fehlende Zuordnung reparieren, bestehende
        # Tabs und verschobene Felder samt Regeln unangetastet lassen.
        pauschalkeys = {feld['key'] for feld in pauschalfelder()}
        if (not any(tab.get('titel') == TAB for tab in tabs if isinstance(tab, dict))
                and any(feld.get('tab') == TAB and feld.get('key') in pauschalkeys
                        for feld in felder if isinstance(feld, dict))):
            tabs.append({'titel': TAB, 'bereiche': []})
            ergaenzt = True
        return ergaenzt
    standard = vertragsfelder()
    vertragskeys = {feld['key'] for feld in [*standard, *pauschalfelder()]}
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
    _pauschalformular(cfg, felder)
    return True
