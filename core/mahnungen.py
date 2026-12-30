"""Mahnungen sind eigenständige Zahlungsaufforderungen, keine Rechnungspositionen.

In älteren Versionen wurden Mahngebühren direkt in Rechnungspositionen und
Gesamtsummen geschrieben. Die folgenden reinen Funktionen trennen diese
Mahngebühren wieder, ohne manuell angelegte Positionen anzutasten.
"""
from copy import deepcopy
from datetime import datetime
from math import isclose
import uuid


def _betrag(wert):
    try:
        return round(float(wert or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def legacy_mahnpositionen(rechnung):
    """Finde ausschließlich eindeutig zugeordnete, automatisch erzeugte Positionen.

    Keine generische Suche nach 'Mahngebühr': selbst eingegebene Positionen
    oder geänderte Preise sind keine geeigneten Migrationskandidaten.
    """
    result = []
    kandidaten = list(rechnung.get('mahnungen') or [])
    for index, item in enumerate(rechnung.get('items') or []):
        if not isinstance(item, dict):
            continue
        for m in kandidaten:
            stufe = m.get('stufe')
            if (item.get('name') == f'{stufe}. Mahngebühr'
                    and item.get('beschreibung') == 'Bearbeitungsgebühr für Zahlungsverzug'
                    and isclose(_betrag(item.get('preis')), _betrag(m.get('gebuehr')), abs_tol=0.005)
                    and _betrag(item.get('menge', 1)) == 1
                    and _betrag(item.get('mwst')) == 0):
                result.append(index)
                kandidaten.remove(m)  # pro Mahnung höchstens eine Position
                break
    return result


def getrennte_rechnung(rechnung):
    """Repariere alte, offene Rechnungen einmalig und revisionslesbar.

    Bereits bezahlte oder stornierte Belege bleiben buchhalterisch unangetastet.
    Originale der herausgelösten Positionen werden im Beleg für den
    Prüfpfad mitgespeichert. Mahnungs-Metadaten und PDFs bleiben erhalten.
    """
    if rechnung.get('typ') not in ('Rechnung', 'Anforderung'):
        return False
    if rechnung.get('status') in ('bezahlt', 'storniert', 'abgebrochen'):
        return False
    indices = set(legacy_mahnpositionen(rechnung))
    if not indices:
        return False
    vorher = rechnung.get('items') or []
    entfernt = [deepcopy(item) for i, item in enumerate(vorher) if i in indices]
    rechnung['items'] = [item for i, item in enumerate(vorher) if i not in indices]
    wert = sum(_betrag(i.get('preis')) * _betrag(i.get('menge', 1)) for i in entfernt)
    rechnung['gesamtbetrag'] = round(_betrag(rechnung.get('gesamtbetrag')) - wert, 2)
    rechnung.setdefault('historische_mahnpositionen_korrektur', []).append({
        'grund': 'Automatisch hinzugefügte Mahngebühren von Rechnung getrennt',
        'positionen': entfernt,
        'abgezogener_betrag': round(wert, 2),
    })
    return True


def mahndokument(rechnung, *, nummer, stufe, gebuehr, faellig, titel, intro):
    """Unabhängige PDF-/Word-Daten für die neue Mahnung erstellen.

    Die Ursprungsrechnung wird weder in-place verändert noch um zusätzliche
    Positionen oder Beträge erweitert. Frühere offene Mahngebühren erscheinen
    nur auf dem Mahndokument, nicht auf dem zugrunde liegenden Rechnungs-PDF.
    """
    rec = deepcopy(rechnung)
    # Der Issuer der neuen Mahnung ist nicht der Aussteller der Rechnung.
    # Der Erstellungsablauf setzt den angemeldeten tatsächlichen Bearbeiter.
    rec.pop('bearbeiter', None)
    rec.pop('ersteller', None)
    rec['id'] = uuid.uuid4().hex
    rec['typ'] = 'Mahnung'
    rec['rechnungsnummer'] = nummer
    rec['datum'] = datetime.now().strftime('%d.%m.%Y')
    rec['uhrzeit'] = datetime.now().strftime('%H:%M:%S')
    rec['mahnstufe'] = stufe
    rec['rechnung_fuer'] = rechnung.get('rechnungsnummer', '')
    basis = f'{stufe}. Mahnung'
    bezeichnung = str(titel or '').strip()
    if not bezeichnung or bezeichnung.casefold() == basis.casefold():
        rec['pdf_titel_override'] = basis
    elif any(bezeichnung.casefold().startswith(basis.casefold() + trenn)
             for trenn in (' - ', ' – ', ' — ', ':')):
        rec['pdf_titel_override'] = bezeichnung
    else:
        rec['pdf_titel_override'] = f'{basis} – {bezeichnung}'
    # Betreff der ursprünglichen Rechnung darf nicht nochmals an den
    # Mahnungstitel angehängt werden.
    rec['betreff'] = ''
    rec['intro_text'] = intro
    rec['faellig'] = faellig
    rec['pdf_pfad'] = None
    # Eine Rechnung kann eine manuell bearbeitete ReportLab-PDF oder
    # Dokumentinstanz enthalten. Diese darf die Mahnung nicht übernehmen,
    # sonst würde das Originalrechnungs-PDF unverändert erneut erscheinen.
    for key in list(rec):
        # Mahnung ist kein neuer Kassenvorgang. Die TSE-Daten gehören
        # ausschließlich zur unveränderten Ursprungsrechnung.
        if (key in {'tse', 'kasse', 'bon_only'}
                or key.startswith(('reportlab_', 'original_pdf', 'native_pdf', 'tse_'))):
            rec.pop(key)
    rec['mahnungen'] = []  # verhindert rekursive Anzeige alter Mahndatensätze
    # Alte Gebührenpositionen nicht nochmals in das Mahndokument kopieren.
    alt_indices = set(legacy_mahnpositionen(rechnung))
    rec['items'] = [i for n, i in enumerate(rec.get('items') or [])
                    if n not in alt_indices]
    orig_betrag = _betrag(rechnung.get('gesamtbetrag')) - sum(
        _betrag((rechnung.get('items') or [])[idx].get('preis'))
        * _betrag((rechnung.get('items') or [])[idx].get('menge', 1))
        for idx in alt_indices)
    aktive = sorted((m for m in rechnung.get('mahnungen') or []
                    if m.get('status') not in ('storniert','bezahlt','abgebrochen','entwurf')),
                   key=lambda m: m.get('stufe') or 0)
    gebuehren_gesamt = 0.0
    for m in aktive:
        wert = _betrag(m.get('gebuehr'))
        if wert > 0:
            rec['items'].append({
                'name': f"{m.get('stufe')}. Mahngebühr",
                'beschreibung': 'Bearbeitungsgebühr für Zahlungsverzug',
                'menge': 1, 'preis': wert, 'mwst': 0.0})
            gebuehren_gesamt += wert
    wert = _betrag(gebuehr)
    if wert > 0:
        rec['items'].append({
            'name': f'{stufe}. Mahngebühr',
            'beschreibung': 'Bearbeitungsgebühr für Zahlungsverzug',
            'menge': 1, 'preis': wert, 'mwst': 0.0})
        gebuehren_gesamt += wert
    rec['gesamtbetrag'] = round(orig_betrag + gebuehren_gesamt, 2)
    return rec
