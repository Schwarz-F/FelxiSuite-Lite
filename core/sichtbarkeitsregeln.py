"""Deklarative Wenn-dann-Regeln für Masken und Register (ohne eval).

Eine Regel ist z. B. ``{'feld': 'kundentyp', 'werte': ['Geschäft']}``.
Die Sonderbedingung ``vorlagen_engine`` wird in Dokumentmasken eingesetzt.
Leere Regeln bedeuten immer: keine Einschränkung.
"""

def regel_gueltig(regel):
    if not isinstance(regel, dict):
        return False
    if not regel:
        return True
    return (isinstance(regel.get('feld'), str) and bool(regel['feld'].strip())
            and isinstance(regel.get('werte'), list)
            and 0 < len(regel['werte']) <= 60
            and all(isinstance(v, (str, int, float, bool))
                    and len(str(v)) <= 120 for v in regel['werte'])
            and regel.get('operator', 'ist') in ('ist', 'ist_nicht'))


def sichtbar_wenn(regel, werte):
    """Auswertung ausschließlich über übergebene Werte, ohne Datenzugriff."""
    if not regel:
        return True
    if not regel_gueltig(regel):
        return False
    actual = str((werte or {}).get(regel['feld'], '')).strip().casefold()
    found = actual in {str(v).strip().casefold() for v in regel['werte']}
    return not found if regel.get('operator') == 'ist_nicht' else found


# Migration der bisherigen fest verdrahteten Privatkunden-Sichtbarkeit.
# Sobald Benutzer die Regeln in Einstellungen/Daten speichern, haben diese
# ausdrücklich Vorrang – auch wenn sie eine Regel entfernen.
KUNDEN_STANDARD_REGISTERREGELN = {
    'Firma': {'feld': 'kundentyp', 'werte': ['Geschäft']},
    'Ansprechpartner': {'feld': 'kundentyp', 'werte': ['Geschäft']},
}


def registerregeln(config, ziel):
    configured = config.get('tab_sichtbar_wenn')
    if configured is not None:
        return configured
    return KUNDEN_STANDARD_REGISTERREGELN if ziel == 'kunden' else {}
