"""Issuer: only recorded identity, never the active identity on old documents."""
UNKNOWN_ISSUER = "Nicht dokumentiert"


def _identity(value):
    return value.strip() if isinstance(value, str) else ""


def session_issuer(session):
    """Snapshot the identity of the actual authenticated document author."""
    return _identity(getattr(session, "name", None)) or _identity(getattr(session, "login", None))


def dokument_issuer(record=None, meta=None):
    """For rendering only; unknown historical authors remain explicitly unknown."""
    record = record if isinstance(record, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    return (_identity(record.get("bearbeiter")) or _identity(meta.get("bearbeiter"))
            or _identity(record.get("ersteller")) or _identity(meta.get("ersteller"))
            or UNKNOWN_ISSUER)
