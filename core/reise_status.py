"""Travel draft completion without altering other types or a user's status policy."""


def reiseentwurf_fertigstellen(record, belege, status_neu):
    """Complete an explicitly saved travel draft on normal document save.

    A configurable 'entwurf' default is honored. When removing the draft
    suffix would conflict with another document number, keep that number
    unchanged instead of overwriting the other document.
    """
    if (record.get('typ') != 'Reiseplanung'
            or str(status_neu or '').strip().lower() == 'entwurf'):
        return record
    if record.get('entwurf'):
        record.pop('entwurf', None)
        nummer = str(record.get('rechnungsnummer') or '')
        if nummer.endswith('-ENTWURF'):
            base = nummer[:-len('-ENTWURF')]
            if base and not any(other.get('rechnungsnummer') == base
                                and other.get('id') != record.get('id')
                                for other in belege):
                record['rechnungsnummer'] = base
    record['status'] = status_neu or 'ausgestellt'
    return record
