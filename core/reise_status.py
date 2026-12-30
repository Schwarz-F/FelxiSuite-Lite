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
    from core.entwurfsablage import ist_entwurf, ohne_entwurfsmarker, hat_signatur
    if ist_entwurf(record):
        nummer = str(record.get('rechnungsnummer') or '')
        base = ohne_entwurfsmarker(nummer)
        if hat_signatur(record) or not base or any(other.get('rechnungsnummer') == base
                           and other.get('id') != record.get('id') for other in belege):
            # Keep the draft unfinished rather than publish a number with a
            # draft marker. The editor asks for a free final number first.
            record.update(entwurf=True, status='entwurf')
            return record
        record['rechnungsnummer'] = base
        record.pop('entwurf', None)
    record['status'] = status_neu or 'ausgestellt'
    return record
