"""Qt-unabhängige Aufbereitung automatisch erzeugter Auftragsaushänge.

Berechnet Lieferscheine und Leistungsnachweise nur aus Belegdaten und
Workflow-Konfiguration. Speicherung/Signatur/Ausgabe bleiben Sache des
aufrufenden Geschäftsfalls. So können alle Auftragsdokumente zusammen
committet werden, statt einen zweiten ungeschützten Speichervorgang zu nutzen.
"""
from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from core.workflow import workflow_fuer, aufteilen_nach_art


def vorbereiten_aushang_dokumente(auftrag, art_wahl, vorhandene, nummer_fuer):
    """Neu benötigte Aushänge ohne DB-/UI-Nebenwirkungen erzeugen.

    ``nummer_fuer(typ)`` ist ein vom Aufrufer bereitgestellter Nummerngeber;
    der Aufrufer verwaltet seine SQLite-Transaktionsgrenze selbst.
    """
    teile = aufteilen_nach_art(auftrag.get('items') or [])
    if not teile:
        return []
    wf = workflow_fuer(auftrag.get('auftragsart') or 'Bestellung')
    erlaubt = set(wf['rechnung_auf'])
    wuensche = {'Produkt': ['Lieferschein'],
                'Dienstleistung': ['Leistungsnachweis'],
                'Gemischt': ['Lieferschein', 'Leistungsnachweis']}
    wunsch = wuensche.get(art_wahl)
    if wunsch is None:
        wunsch = [typ for typ in ('Lieferschein', 'Leistungsnachweis')
                  if typ in teile]
    bestellnr = auftrag.get('bestellnr') or auftrag.get('rechnungsnummer', '')
    dokumente = []
    from core.beleg_hierarchie import gleiche_firma, firmenindex
    index = firmenindex()
    bereits = {(rec.get('typ'), rec.get('bestellnr')) for rec in vorhandene
               if rec.get('status') != 'storniert' and gleiche_firma(auftrag, rec, index)}
    jetzt = datetime.now()
    for typ in wunsch:
        if typ not in erlaubt or typ not in teile or (typ, bestellnr) in bereits:
            continue
        nummer = nummer_fuer(typ)
        dokumente.append({
            'id': uuid4().hex, 'rechnungsnummer': nummer, 'typ': typ,
            'firma_snapshot': auftrag.get('firma_snapshot', {}),
            'empfaenger': dict(auftrag.get('empfaenger') or {}),
            'items': [dict(item) for item in teile[typ]],
            'footer_notes': '', 'bemerkung': '', 'freitext': '',
            'datum': jetzt.strftime('%d.%m.%Y'),
            'uhrzeit': jetzt.strftime('%H:%M:%S'),
            'faellig': None, 'gesamtbetrag': 0.0,
            'bezahlter_betrag': 0.0, 'status': 'ausgestellt',
            'mahnstufe': 0, 'mahnungen': [], 'pdf_pfad': None,
            'zahlung': None, 'bestellnr': bestellnr,
        })
        bereits.add((typ, bestellnr))
    return dokumente
