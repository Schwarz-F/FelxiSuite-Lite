"""Systemfeld-Beschriftungen aus dem zentralen Daten-Designer anwenden.

Die ursprünglichen Fachwidgets und ihre gespeicherten Daten bleiben identisch.
Hier werden ausschließlich Darstellung und (bei QFormLayout) explizite
Einfach/Erweitert-Einstellungen übernommen.
"""
from PySide6.QtWidgets import QLabel, QFormLayout
from core.stammdaten_feldkatalog import system_felder
from core.stammdaten_eigenschaften import laden, modus_sichtbar

_ALIASE = {
    'kunden': {
        'name': ('Empfänger',), 'strasse': ('Straße, Hausnummer',),
        'plz': ('PLZ',), 'unternehmen_profil': ('Zugeordnet zu',),
        'kundennr': ('Kundennummer',), 'ustid': ('USt-IdNr.',),
    },
    'artikel': {
        'name': ('Bezeichnung',), 'artikelnr': ('Artikelnummer',),
        'ean': ('EAN/Barcode',), 'mwst': ('Steuersatz',),
        'ek_preis': ('EK Ø',), 'vk_preis': ('VK',), 'mhd': ('MHD / Charge',),
        'hs_code': ('Zolltarifnummer (HS-Code)',),
    },
    'personal': {'personengruppe': ('Personengruppe (PGRS)',),
                 'beitragsgruppe': ('Beitragsgruppe (BGRS)',)},
}


def anwenden(root, ziel, modus='alle', *, configuration=None):
    if root is None:
        return 0
    fields = system_felder(ziel, (laden(ziel) if configuration is None else configuration).get('system_felder'))
    known = {}
    for f in fields:
        # Nur tatsächlich bereits implementierte Qt-Eingabefelder erfassen.
        for name in (f['_original_label'],) + _ALIASE.get(ziel, {}).get(f['key'], ()):
            known.setdefault(name.rstrip(':').casefold(), f)
    n = 0
    for label in root.findChildren(QLabel):
        key = label.property('_stammdaten_schluessel')
        # Zwei Fachbereiche (Kunden/Firma) benutzen dieselbe Tab-Oberfläche.
        # Ein Feld wie 'name' darf nicht auf das Namensfeld eines anderen
        # Bereichs übergreifen.
        alte_zuordnung = label.property('_stammdaten_ziel')
        if key and alte_zuordnung != ziel:
            continue
        if key:
            field = next((x for x in fields if x['key'] == key), None)
        else:
            text = label.text().rstrip(':').strip().casefold()
            field = known.get(text)
            if field:
                label.setProperty('_stammdaten_schluessel', field['key'])
                label.setProperty('_stammdaten_ziel', ziel)
                label.setProperty('_stammdaten_suffix', ':' if label.text().endswith(':') else '')
        if not field:
            continue
        text = field['label'] + (label.property('_stammdaten_suffix') or '')
        if label.text() != text:
            label.setText(text)
            n += 1
        # Eine QFormLayout-Zeile kann sicher ausgeblendet werden, ein
        # beliebiges QGridLayout hingegen nicht ohne seine Zellennachbarn.
        parent = label.parentWidget()
        layout = parent.layout() if parent else None
        if isinstance(layout, QFormLayout):
            row, role = layout.getWidgetPosition(label)
            if row >= 0 and role == QFormLayout.LabelRole:
                visible = modus_sichtbar(field.get('modus'), modus)
                if not visible:
                    if not label.property('_stammdaten_modus_hidden'):
                        label.setProperty('_stammdaten_modus_hidden', True)
                        layout.setRowVisible(row, False)
                elif label.property('_stammdaten_modus_hidden'):
                    layout.setRowVisible(row, True)
                    label.setProperty('_stammdaten_modus_hidden', False)
    return n
