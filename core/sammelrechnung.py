"""Fachliche Auswahl für Sammelrechnungen, ohne Qt-Abhängigkeit."""


def rechnungs_kunde(record):
    """Name des Empfängers, auch für historische Belege ohne Kundennummer."""
    return str((record.get('empfaenger') or {}).get('name') or '(ohne Kundenname)')


def sammelrechnungs_quellen(records):
    """Bereits zugeordnete, stornierte oder unfertige Rechnungen ausschließen."""
    from core.beleg_regeln import ist_eingang
    return [r for r in records
            if r.get('typ') in ('Rechnung', 'Anforderung')
            and not ist_eingang(r)
            and r.get('status') not in ('storniert', 'entwurf', 'abgebrochen')
            and not r.get('entwurf')
            and not r.get('in_sammelrechnung')
            and not r.get('sammelrechnung')]


def kandidaten_fuer_kunden(records, name):
    return [r for r in sammelrechnungs_quellen(records)
            if rechnungs_kunde(r) == name]
