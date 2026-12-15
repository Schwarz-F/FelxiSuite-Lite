"""Firmenzuordnung, Freigabe und Archivfilter für Kunden (UI-unabhängig).

Bestandskunden ohne Firmenprofil bleiben unverändert und sind explizit
über 'Ohne Zuordnung' auffindbar. Keine automatische Datenumschreibung.
"""

def profilname(profil):
    if isinstance(profil, dict):
        return str(profil.get('profil_name') or '').strip()
    return str(profil or '').strip()


def neue_zuordnung(gewaehlter_filter, aktives_profil):
    """Bei konkreter Firmenauswahl gehört ein neuer Kunde zu dieser Firma.

    Bei Sammelfiltern wird das in der Hauptnavigation aktive Firmenprofil
    verwendet. Ist keines gewählt, muss vor dem Speichern zugeordnet werden.
    """
    return (profilname(gewaehlter_filter)[6:] if
            profilname(gewaehlter_filter).startswith('firma:')
            else profilname(aktives_profil))


def sichtbar(kunde, firmenfilter='aktuell', aktives_profil='', archiv='aktiv',
            typ='alle', freigabe='alle'):
    kunde = kunde or {}
    eigentuemer = profilname(kunde.get('unternehmen_profil'))
    geteilt = bool(kunde.get('unternehmensuebergreifend'))
    archiviert = bool(kunde.get('archiviert'))
    if archiv == 'aktiv' and archiviert or archiv == 'archiv' and not archiviert:
        return False
    if typ == 'privat' and kunde.get('kundentyp') != 'Privat':
        return False
    if typ == 'geschaeft' and kunde.get('kundentyp') != 'Geschäft':
        return False
    if freigabe == 'geteilt' and not geteilt or freigabe == 'lokal' and geteilt:
        return False
    if firmenfilter == 'alle':
        return True
    if firmenfilter == 'unzugeordnet':
        return not eigentuemer
    if firmenfilter == 'geteilt':
        return geteilt
    ausgew = (profilname(firmenfilter)[6:] if
              profilname(firmenfilter).startswith('firma:')
              else profilname(aktives_profil))
    if not ausgew:
        return not eigentuemer or geteilt
    return eigentuemer == ausgew or geteilt


def archivieren(kunden, kundennr, archiviert=True):
    """Nur den gewählten Kunden verändern; Fremddaten nicht verlieren."""
    gefunden = False
    result = []
    for raw in kunden:
        k = dict(raw)
        if str(k.get('kundennr') or '') == str(kundennr or '') and kundennr:
            k['archiviert'] = bool(archiviert)
            gefunden = True
        result.append(k)
    if not gefunden:
        raise ValueError('Kunde nicht gefunden')
    return result


def numerisch(wert, standard=0):
    """Alte Kunden-Konditionen als Zahl lesen (auch '14 Tage', '2,50 %')."""
    if wert is None or wert == '':
        return float(standard)
    if isinstance(wert, (float, int)):
        return float(wert)
    import re
    text = str(wert).strip().replace('\u00a0', ' ')
    match = re.search(r'-?\d[\d\s.,]*', text)
    if not match:
        return float(standard)
    number = match.group().replace(' ', '')
    if ',' in number and '.' in number:
        number = number.replace('.', '').replace(',', '.') if number.rfind(',') > number.rfind('.') else number.replace(',', '')
    elif ',' in number:
        number = number.replace(',', '.')
    try:
        return float(number)
    except ValueError:
        return float(standard)
